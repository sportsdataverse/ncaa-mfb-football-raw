"""Live end-to-end runner: discover an MFB season -> capture rosters + raw bundles.

Holds ONE transport session (no per-call relaunch -> avoids the patchright EPIPE
relaunch storm). Transport preference order:

1. ``NCAA_VENDOR`` (e.g. ``decodo_patchright``) -- the canary-proven transport
   from ``canary_vendors.toml`` at the repo root (Decodo US sticky residential;
   a new exit IP after a denial). This is what the mbb/wbb sweeps ride.
2. ``MFB_PROXY_POOL`` (comma-separated US residential proxy URLs) driving a
   plain ``NcaaFetcher.with_browser`` session.

    NCAA_VENDOR=decodo_patchright \\
        python mfb_run.py --academic-year 2026 --division 11 --out .. --max-contests 20

Discovery persists the team list (``mfb/teams/html/``) and every team page
(``mfb/schedules/html/{ay}/`` -- the schedule source) as a side effect;
``--rosters`` additionally sweeps ``teams/{id}/roster`` pages. All stages are
file-exists resumable.
"""

from __future__ import annotations

import argparse
import os
import random
import sys
from pathlib import Path

from ncaa_mfb_raw_scrape.mfb_capture import capture_season
from ncaa_mfb_raw_scrape.mfb_discover import (
    browser_fetch_fn,
    capture_rosters,
    discover_season,
    discover_teams,
    scoreboard_team_ids,
    vendor_fetch_fn,
)


def main(argv: "list[str] | None" = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--academic-year",
        type=int,
        default=2026,
        help="ENDING year: 2026 = fall-2025 season",
    )
    ap.add_argument(
        "--division",
        type=int,
        default=11,
        help="11 = FBS, 12 = FCS, 2 = D-II, 3 = D-III (2 and 3 only with --out <repo>/d23: "
        "the published season is every team page under <repo>/mfb)",
    )
    ap.add_argument("--out", default="..", help="repo root for the mfb/ raw tree")
    ap.add_argument(
        "--max-contests",
        type=int,
        default=None,
        help="stop after N new captures (chunk)",
    )
    ap.add_argument(
        "--rosters", action="store_true", help="also sweep teams/{id}/roster pages"
    )
    ap.add_argument(
        "--skip-games",
        action="store_true",
        help="discovery (+ rosters) only; no game bundles",
    )
    ap.add_argument(
        "--refresh-discovery",
        action="store_true",
        help="re-fetch the team list + team pages instead of reading the saved "
        "copies. Required for an in-progress season: team pages only link a "
        "contest after it is played",
    )
    ap.add_argument(
        "--scoreboard-days",
        type=int,
        default=None,
        metavar="N",
        help="refresh only the pages of teams on the division's scoreboards for "
        "yesterday, today and N days before (instead of --refresh-discovery's "
        "every-team re-crawl); single process only",
    )
    ap.add_argument(
        "--shard",
        default="0/1",
        help="i/N parallel-worker shard: worker i of N takes contests[i::N] and a "
        "disjoint slice of the sticky-port pool (run N separate PROCESSES)",
    )
    args = ap.parse_args(argv)
    shard_i, shard_n = (int(x) for x in args.shard.split("/", 1))
    if args.division in (2, 3) and (Path(args.out).resolve() / "python").exists():
        ap.error("D-II/III need their own tree (--out <repo>/d23): everything under <repo>/mfb is published")
    if args.refresh_discovery and shard_n > 1 and not args.skip_games:
        # A sharded refresh walks only its slice of teams, so its contest list
        # is partial; sharding that again for capture would silently drop games.
        ap.error(
            "--refresh-discovery with --shard needs --skip-games: refresh the "
            "pages in one sharded pass, then capture in a second pass without it"
        )

    if args.scoreboard_days is not None and (shard_n > 1 or args.refresh_discovery):
        ap.error("--scoreboard-days runs as one process and replaces --refresh-discovery")

    if os.environ.get("NCAA_VENDOR"):
        print(
            f"transport: NCAA_VENDOR={os.environ['NCAA_VENDOR']} (canary_vendors.toml) "
            f"shard {shard_i}/{shard_n}",
            flush=True,
        )
        # the vendor file is the repo's, also when --out is another tree (D-II/III: <repo>/d23)
        repo = Path(__file__).resolve().parents[2]
        fetch = vendor_fetch_fn(repo, shard_i=shard_i, shard_n=shard_n)
    else:
        pool = [p for p in os.environ.get("MFB_PROXY_POOL", "").split(",") if p.strip()]
        if not pool:
            print(
                "WARNING: no NCAA_VENDOR and MFB_PROXY_POOL empty -- capture needs a "
                "US residential transport",
                file=sys.stderr,
            )
        fetch = browser_fetch_fn(proxy_pool=pool or None)

    teams = discover_teams(
        args.academic_year,
        args.division,
        fetch_fn=fetch,
        save_dir=args.out,
        refresh=args.refresh_discovery and shard_i == 0,
    )
    print(
        f"discovered {len(teams)} MFB teams (ay={args.academic_year} div={args.division})",
        flush=True,
    )
    played = None
    if args.scoreboard_days is not None:
        sb_contests, sb_teams = scoreboard_team_ids(
            args.division, fetch, lookback_days=args.scoreboard_days
        )
        played = set(sb_teams) & set(teams)
        print(
            f"scoreboard: {len(sb_contests)} contests, {len(played)} division teams "
            f"to refresh (last {args.scoreboard_days} days + yesterday/today)",
            flush=True,
        )
    # With --refresh-discovery this fetches the team list a second time (one
    # page per division) -- accepted over threading the list through.
    ids = discover_season(
        args.academic_year,
        args.division,
        fetch_fn=fetch,
        save_dir=args.out,
        refresh=args.refresh_discovery,
        team_shard=(shard_i, shard_n) if args.refresh_discovery else (0, 1),
        refresh_teams=played,
    )
    print(f"discovered {len(ids)} MFB contests", flush=True)

    if args.rosters:
        # Same team slice as the sharded discovery above. Unsliced, every shard
        # walked all teams: 12 shards raced one list, ~6x duplicate roster
        # fetches against stats.ncaa.org (caught live 2026-09-17).
        rstats = capture_rosters(teams[shard_i::shard_n], fetch, args.out, args.academic_year)
        print(f"rosters: {rstats}", flush=True)

    if args.skip_games:
        return 0
    if shard_n > 1:
        ids = ids[shard_i::shard_n]
        print(f"shard {shard_i}/{shard_n}: {len(ids)} contests", flush=True)
    random.shuffle(ids)  # so a run of bad games does not trip the breaker at the same place every time
    stats = capture_season(ids, fetch, args.out, args.academic_year, max_contests=args.max_contests)
    print(f"capture: {stats}", flush=True)
    # non-zero only if nothing captured AND something failed (a real ban), so a
    # fully-resumed run (all skipped) still exits 0.
    return 1 if stats["captured"] == 0 and stats["failed"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
