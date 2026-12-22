"""Capture raw MFB game bundles from stats.ncaa.org -- idempotent + resumable.

Fetches all game-detail tabs -- ``/contests/{id}/play_by_play`` plus
``box_score``, ``team_stats``, ``individual_stats``, ``drives`` and
``officials`` -- via an injectable ``fetch_fn`` (live: a held
``NcaaFetcher.with_browser`` session) and writes one gzipped JSON bundle per
contest to ``{out_dir}/mfb/raw/{ay}/{id}.json.gz`` -- the tree stage 03 +
the sdv-py ``cfb_ncaa_*`` parsers read. ``play_by_play`` is the validity gate;
the other tabs are best-effort (stored as ``null`` if a fetch fails). A game of a
finished season whose play-by-play the site never got is kept for its box score. Resume is
file-exists based (Ctrl-C safe). A consecutive-failure breaker hard-stops a
ban/challenge storm instead of grinding.
"""

from __future__ import annotations

import gzip
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

FetchFn = Callable[..., str]  # (path, force=False) -> html

_MIN_PBP_BYTES = 40_000  # a real MFB pbp page is ~100 KB; a stub/ban is < 2 KB
# Extra game-detail tabs captured alongside play_by_play (best-effort). Each maps
# to a stats.ncaa.org ``/contests/{id}/{tab}`` page and a sdv-py cfb_ncaa parser.
_EXTRA_TABS = ("box_score", "team_stats", "individual_stats", "drives", "officials")


def bundle_path(
    contest_id: "str | int", out_dir: "str | Path", academic_year: int
) -> Path:
    # mfb/raw/{ay}/ mirrors the mbb/wbb sibling layout ({lg}/raw/{season}/{id}.json.gz);
    # the parsed+enriched tree lives at mfb/json/ (stage 03).
    return Path(out_dir) / "mfb" / "raw" / str(academic_year) / f"{contest_id}.json.gz"


def is_captured(
    contest_id: "str | int", out_dir: "str | Path", academic_year: int
) -> bool:
    """Resume predicate -- a bundle already on disk is skipped."""
    return bundle_path(contest_id, out_dir, academic_year).exists()


def _looks_real(html: "Optional[str]") -> bool:
    return bool(html) and len(html) >= _MIN_PBP_BYTES and "drives" in html.lower()


def _never_got_pbp(html: "Optional[str]", contest_id: "str | int", academic_year: int) -> bool:
    """A whole page of a finished season: a final score in its header, but no plays.

    During the season such a page may only be waiting for its plays, so it stays a failed capture.
    """
    if date.today() < date(academic_year, 2, 1) or not (html or "").rstrip().endswith("</html>"):
        return False
    from sportsdataverse.cfb import parse_cfb_ncaa_linescore

    finals = parse_cfb_ncaa_linescore(html, contest_id=str(contest_id)).select("team", "final").unique()
    return finals.height == 2 and (finals["final"].sum() or 0) > 0


def capture_contest(
    fetch_fn: FetchFn, contest_id: "str | int", out_dir: "str | Path", academic_year: int
) -> str:
    """Fetch + persist one contest bundle.

    Returns ``"skipped"`` (already captured), ``"captured"``, or ``"failed"``
    (fetch raised, or the pbp page was not real content). A finished season's game without
    plays is ``"captured"`` with its near-empty pbp page, but only if its box score came too.
    """
    if is_captured(contest_id, out_dir, academic_year):
        return "skipped"
    pbp_path = f"contests/{contest_id}/play_by_play"
    try:
        pbp = fetch_fn(pbp_path)
    except Exception:  # noqa: BLE001 - any transport failure = a failed capture, breaker counts it
        return "failed"
    # The live fetcher is cache-first and caches whatever came back, real or
    # not. A short page (pbp not posted yet, or a stub) would otherwise be
    # re-served from .ncaa_fetch_cache on every later run and fail forever:
    # 2026-09-14, contests 6586107 + 6607050 -- both final, both cached at
    # ~23 KB. One forced re-fetch before calling it failed.
    forced = no_plays = False
    if not _looks_real(pbp):
        try:
            pbp = fetch_fn(pbp_path, force=True)
        except Exception:  # noqa: BLE001
            return "failed"
        forced = True
        no_plays = not _looks_real(pbp)
        if no_plays and not _never_got_pbp(pbp, contest_id, academic_year):
            return "failed"
    bundle: "dict[str, object]" = {"contest_id": str(contest_id), "play_by_play": pbp}
    for tab in _EXTRA_TABS:  # best-effort; pbp already landed, so a tab miss is null
        try:
            # a stale cached pbp means its sibling tabs were cached at the same
            # moment: re-fetch them too, or the bundle mixes two snapshots
            tab_path = f"contests/{contest_id}/{tab}"
            bundle[tab] = fetch_fn(tab_path, force=True) if forced else fetch_fn(tab_path)
        except Exception:  # noqa: BLE001
            bundle[tab] = None
    if no_plays and not bundle["box_score"]:  # nothing worth keeping, and a file would end the retries
        return "failed"
    bundle["captured_at"] = datetime.now(timezone.utc).isoformat()
    path = bundle_path(contest_id, out_dir, academic_year)
    path.parent.mkdir(parents=True, exist_ok=True)
    # tmp + rename: resume is file-EXISTS, so a worker killed mid-write would
    # otherwise leave a truncated bundle that every later run skips as captured.
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as fh:
        json.dump(bundle, fh)
    os.replace(tmp, path)
    return "captured"


def capture_season(
    contest_ids: Iterable["str | int"],
    fetch_fn: FetchFn,
    out_dir: "str | Path",
    academic_year: int,
    *,
    max_contests: "Optional[int]" = None,
    max_consecutive_failures: int = 25,
    log_every: int = 10,
) -> "dict[str, int]":
    """Capture every not-yet-captured contest. Idempotent; hard-stops on a storm.

    Args:
        contest_ids: from ``mfb_discover.discover_season``.
        fetch_fn: ``(path) -> html`` (hold one browser session -- no per-call relaunch).
        out_dir: repo root for the ``mfb/`` raw tree.
        max_contests: stop after this many NEW captures (chunking; None = all).
        max_consecutive_failures: trip the breaker after this many failures in a row.

    Returns:
        ``{"captured": n, "skipped": n, "failed": n}``.

    Raises:
        RuntimeError: the failure breaker tripped (likely a ban / unsolved
            challenge storm) -- raised loudly so a launcher exits non-zero.
    """
    stats = {"captured": 0, "skipped": 0, "failed": 0}
    consecutive = 0
    for contest_id in contest_ids:
        if max_contests is not None and stats["captured"] >= max_contests:
            break
        result = capture_contest(fetch_fn, contest_id, out_dir, academic_year)
        stats[result] += 1
        if result != "skipped":  # a stored game says nothing about the site
            consecutive = consecutive + 1 if result == "failed" else 0
        if (
            log_every
            and result != "skipped"
            and (stats["captured"] + stats["failed"]) % log_every == 0
        ):
            print(f"games: {stats}", flush=True)
        if consecutive >= max_consecutive_failures:
            raise RuntimeError(
                f"{consecutive} consecutive failures -- breaker tripped "
                f"(likely a ban / unsolved-challenge storm); captured "
                f"{stats['captured']} before stopping"
            )
    return stats
