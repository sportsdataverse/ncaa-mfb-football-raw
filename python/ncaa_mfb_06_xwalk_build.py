"""NCAA <-> ESPN game crosswalk for MFB (stage 06).

Writes ``mfb/xwalk/espn_game_id/{ay}.json`` -- one row per NCAA contest:
``{contest_id, espn_game_id, match_method}`` -- plus the derived team map
``mfb/xwalk/espn_team_id.json`` (``{ncaa_team_id: espn_team_id}``, cumulative).

Mirrors the hoops twins' engine (sdv-py ``scrape.ncaa.espn_game_xwalk``) with
one football-specific twist: hoops schedules already carry ESPN team ids (the
bundled crosswalks), football has NO NCAA<->ESPN team crosswalk. So this
BOOTSTRAPS one:

1. score tiers -- match games on ``(date, home/away score)`` exactly, then
   date +/-1 (late kickoffs / UTC vs ET), then the unordered score pair
   (neutral-site orientation flips). Every tier drops keys resolving to more
   than one game on either side, so ambiguity lands on NULL, never a guess.
2. team map -- from the score-matched games, vote ``ncaa_team_id ->
   espn_team_id`` per side; a mapping needs >= 2 co-occurrences and >= 90%
   agreement to be believed. ESPN's list also holds the lower divisions, so two
   different games of one day can share a score: a score match whose teams the
   map contradicts is dropped, and the vote repeated, until none is left. The
   dropped contests go on to the id tiers.
3. id tiers -- the twins' four tiers (exact / date_window / unordered_pair /
   single_team) on the still-unmatched contests, using the voted team map, then
   two that also need the final score: pair_window (both teams, up to 3 days
   apart) and single_team_window (one team, up to a day apart). They catch a
   night game at a neutral site, which ESPN lists on the next UTC day and often
   with home and away the other way round.

A contest that survives everything keeps a NULL ``espn_game_id``; an ESPN game
id claimed by two contests is voided on both (same rule as the twins).

ESPN side: ``sportsdataverse.cfb.load_cfb_schedule(seasons=[ay - 1])`` -- the
one network call per season; the written json is then a pure offline read for
stage 03's enrichment. Seasons are STARTING-year there (2025 = fall-2025);
this repo's tree stays academic-year keyed (ay = season + 1).

That release leaves out some games ESPN has a page for (107 of 2013 to
2020, mostly in FCS conferences). ``--fetch-gaps`` looks the
unmatched contests up on ESPN's daily scoreboards and keeps the games it finds
in ``mfb/xwalk/espn_schedule_gaps.json``, which every later run reads offline.

Usage::

    bash scripts/run_06_xwalk.sh --academic-year 2026     # the repo's locked .venv
    python python/ncaa_mfb_06_xwalk_build.py --all          # 2014..2026
    bash scripts/run_06_xwalk.sh --all --fetch-gaps         # also asks ESPN's scoreboards
"""

from __future__ import annotations

import argparse
import gzip
import json
from datetime import date, timedelta
from pathlib import Path
from typing import List, Optional

import polars as pl

REPO_ROOT = Path(__file__).resolve().parents[1]

#: Tier labels, in the order they are attempted.
MATCH_METHODS = (
    "score_exact",
    "score_window",
    "score_pair",
    "exact",
    "date_window",
    "unordered_pair",
    "single_team",
    "pair_window",
    "single_team_window",
)

#: ESPN scoreboard groups: FBS, FCS, and Divisions II and III (where a few home games of D-I teams are listed).
SCOREBOARD_GROUPS = (80, 81, 35)

#: What the matcher needs of an ESPN game.
GAP_SCHEMA = {
    "espn_game_id": pl.Utf8,
    "game_date": pl.Date,
    "espn_home_id": pl.Utf8,
    "espn_away_id": pl.Utf8,
    "home_points": pl.Int64,
    "away_points": pl.Int64,
}


def xwalk_path(root: Path, academic_year: int) -> Path:
    return root / "mfb" / "xwalk" / "espn_game_id" / f"{academic_year}.json"


def team_map_path(root: Path) -> Path:
    return root / "mfb" / "xwalk" / "espn_team_id.json"


def gap_path(root: Path) -> Path:
    return root / "mfb" / "xwalk" / "espn_schedule_gaps.json"


def _utf8_id(column: str) -> pl.Expr:
    """Int-bearing id column -> Utf8, via Int64 so a float never renders "123.0"."""
    return pl.col(column).cast(pl.Int64).cast(pl.Utf8)


def ncaa_schedule_side(root: Path, academic_year: int) -> pl.DataFrame:
    """One row per contest: date, oriented NCAA team ids + scores.

    Orientation comes from the schedule page's opponent prefix: ``@ X`` means
    the row's own team was AWAY. Both of a contest's two rows describe the same
    game; prefer the copy with both scores present.
    """
    schema = {
        "contest_id": pl.Utf8,
        "game_date": pl.Date,
        "ncaa_home_id": pl.Utf8,
        "ncaa_away_id": pl.Utf8,
        "home_points": pl.Int64,
        "away_points": pl.Int64,
    }
    path = root / "mfb" / "schedules" / "parquet" / f"{academic_year}.parquet"
    if not path.is_file():
        return pl.DataFrame(schema=schema)
    raw = pl.read_parquet(path)
    is_away = pl.col("opponent").str.strip_chars().str.starts_with("@")
    frame = raw.select(
        pl.col("contest_id").cast(pl.Utf8),
        pl.col("date").str.to_date("%m/%d/%Y", strict=False).alias("game_date"),
        pl.when(is_away)
        .then(pl.col("opponent_id"))
        .otherwise(pl.col("team_id"))
        .cast(pl.Utf8)
        .alias("ncaa_home_id"),
        pl.when(is_away)
        .then(pl.col("team_id"))
        .otherwise(pl.col("opponent_id"))
        .cast(pl.Utf8)
        .alias("ncaa_away_id"),
        pl.when(is_away)
        .then(pl.col("opponent_score"))
        .otherwise(pl.col("team_score"))
        .cast(pl.Int64)
        .alias("home_points"),
        pl.when(is_away)
        .then(pl.col("team_score"))
        .otherwise(pl.col("opponent_score"))
        .cast(pl.Int64)
        .alias("away_points"),
    )
    frame = (
        frame.filter(pl.col("contest_id").is_not_null())
        .sort(pl.col("home_points").is_null() | pl.col("away_points").is_null())
        .unique(subset=["contest_id"], keep="first", maintain_order=True)
        .sort("contest_id")
    )
    # Early-era schedule pages (<= ay 2014) carry no result column at all. The
    # stage-03 parsed bundles (mfb/json/{contest_id}.json.gz, in this repo) hold
    # each team's official final keyed by NCAA team id, so fall back to them
    # wherever the schedule row lacks scores. (The old fallback read a
    # mfb/datasets/{ay}/linescore.parquet nothing in this repo writes, so
    # ay2014 silently built with zero scores -> no score tiers -> no team map.)
    missing = frame.filter(pl.col("home_points").is_null()).get_column("contest_id")
    finals = []
    for cid in missing.to_list():
        path = root / "mfb" / "json" / f"{cid}.json.gz"
        if not path.is_file():
            continue
        teams = json.loads(gzip.decompress(path.read_bytes())).get("teams") or []
        finals += [
            {"contest_id": cid, "team": str(t["ncaa_team_id"]), "final": t["final"]}
            for t in teams
            if t.get("ncaa_team_id") and t.get("final") is not None
        ]
    if finals:
        fin = pl.DataFrame(
            finals,
            schema={"contest_id": pl.Utf8, "team": pl.Utf8, "final": pl.Int64},
        ).unique(subset=["contest_id", "team"], keep="first")
        frame = (
            frame.join(
                fin.rename({"team": "ncaa_home_id", "final": "_b_home"}),
                on=["contest_id", "ncaa_home_id"],
                how="left",
            )
            .join(
                fin.rename({"team": "ncaa_away_id", "final": "_b_away"}),
                on=["contest_id", "ncaa_away_id"],
                how="left",
            )
            .select(
                "contest_id",
                "game_date",
                "ncaa_home_id",
                "ncaa_away_id",
                pl.coalesce("home_points", "_b_home").alias("home_points"),
                pl.coalesce("away_points", "_b_away").alias("away_points"),
            )
        )
    return frame


def espn_schedule_side(academic_year: int) -> pl.DataFrame:
    """ESPN/cfbfastR season schedule (the one network call). season = ay - 1."""
    from sportsdataverse.cfb import load_cfb_schedule

    df = load_cfb_schedule(seasons=[academic_year - 1])
    if df.height == 0:
        return df
    return (
        df.select(
            _utf8_id("game_id").alias("espn_game_id"),
            pl.col("start_date")
            .cast(pl.Utf8)
            .str.slice(0, 10)
            .str.to_date("%Y-%m-%d", strict=False)
            .alias("game_date"),
            _utf8_id("home_id").alias("espn_home_id"),
            _utf8_id("away_id").alias("espn_away_id"),
            pl.col("home_points").cast(pl.Int64),
            pl.col("away_points").cast(pl.Int64),
        )
        .drop_nulls(["espn_game_id", "game_date"])
        .unique(subset=["espn_game_id"], keep="first")
    )


def load_gap_games(root: Path, academic_year: int) -> pl.DataFrame:
    """The season's ESPN games that ``load_cfb_schedule`` leaves out, from ``espn_schedule_gaps.json``."""
    path = gap_path(Path(root))
    rows = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    season = rows.get(str(academic_year), [])
    return pl.DataFrame(
        season, schema={**GAP_SCHEMA, "game_date": pl.Utf8}
    ).with_columns(pl.col("game_date").str.to_date("%Y-%m-%d"))


def _with_games(espn: pl.DataFrame, extra: pl.DataFrame) -> pl.DataFrame:
    """``espn`` plus the games of ``extra`` it doesn't hold."""
    new = extra.join(espn, on="espn_game_id", how="anti")
    return pl.concat([espn, new.select(espn.columns)]) if new.height else espn


def scoreboard_games(dates: "list[date]") -> pl.DataFrame:
    """The finished games of ESPN's scoreboards on those days and the days after (UTC)."""
    from sportsdataverse.cfb import espn_cfb_schedule

    days = sorted({d + timedelta(days=k) for d in dates for k in (0, 1)})
    frames = [pl.DataFrame(schema=GAP_SCHEMA)]
    for day in days:
        for group in SCOREBOARD_GROUPS:
            board = espn_cfb_schedule(dates=int(day.strftime("%Y%m%d")), groups=group)
            if board.height == 0:
                continue
            frames.append(
                board.filter(pl.col("status_type_completed") == True).select(  # noqa: E712
                    _utf8_id("game_id").alias("espn_game_id"),
                    pl.col("start_date").str.slice(0, 10).str.to_date("%Y-%m-%d").alias("game_date"),
                    _utf8_id("home_id").alias("espn_home_id"),
                    _utf8_id("away_id").alias("espn_away_id"),
                    pl.col("home_score").cast(pl.Int64).alias("home_points"),
                    pl.col("away_score").cast(pl.Int64).alias("away_points"),
                )
            )
    return pl.concat(frames).unique(subset=["espn_game_id"], keep="first").sort("espn_game_id")


def add_gap_games(root: Path, academic_year: int, games: pl.DataFrame) -> int:
    """Merge ``games`` into ``espn_schedule_gaps.json``; returns how many are new."""
    path = gap_path(root)
    seasons = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    kept = {g["espn_game_id"]: g for g in seasons.get(str(academic_year), [])}
    before = len(kept)
    for game in games.with_columns(pl.col("game_date").cast(pl.Utf8)).to_dicts():
        kept.setdefault(game["espn_game_id"], game)
    if len(kept) > before:
        seasons[str(academic_year)] = [kept[k] for k in sorted(kept)]
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(dict(sorted(seasons.items())), indent=0) + "\n", encoding="utf-8")
        tmp.replace(path)
    return len(kept) - before


def _unambiguous(frame: pl.DataFrame, keys: List[str]) -> pl.DataFrame:
    """``keys -> espn_game_id``, keeping only keys resolving to exactly one game."""
    return (
        frame.group_by(keys)
        .agg(
            pl.col("espn_game_id").n_unique().alias("_candidates"),
            pl.col("espn_game_id").first().alias("espn_game_id"),
        )
        .filter(pl.col("_candidates") == 1)
        .drop("_candidates")
    )


def _apply_tier(
    pending: pl.DataFrame, lookup: pl.DataFrame, keys: List[str], method: str
):
    # NCAA-side keys must also be unambiguous: two contests sharing a key would
    # both grab the same ESPN game -- the collision voider would then kill a
    # pair the next tier could have split correctly.
    counted = pending.with_columns(pl.len().over(keys).alias("_n"))
    joinable = counted.filter(
        (pl.col("_n") == 1) & pl.all_horizontal(pl.col(k).is_not_null() for k in keys)
    ).drop("_n")
    rest = counted.filter(
        (pl.col("_n") > 1) | ~pl.all_horizontal(pl.col(k).is_not_null() for k in keys)
    ).drop("_n")
    joined = joinable.join(lookup, on=keys, how="left")
    matched = joined.filter(pl.col("espn_game_id").is_not_null()).with_columns(
        pl.lit(method, dtype=pl.Utf8).alias("match_method")
    )
    still = pl.concat(
        [joined.filter(pl.col("espn_game_id").is_null()).drop("espn_game_id"), rest]
    )
    return matched, still


def _team_votes(matched: pl.DataFrame, espn: pl.DataFrame) -> pl.DataFrame:
    """Each NCAA team's leading ESPN id over the score-matched games: ``ncaa, espn, n, total``.

    A neutral-site game can have home and away the other way round on ESPN; the score says which side is which.
    """
    flipped = pl.col("home_points") != pl.col("espn_home_points")
    joined = matched.join(
        espn.select(
            "espn_game_id",
            "espn_home_id",
            "espn_away_id",
            pl.col("home_points").alias("espn_home_points"),
        ),
        on="espn_game_id",
    ).with_columns(
        pl.when(flipped).then("espn_away_id").otherwise("espn_home_id").alias("espn_home_id"),
        pl.when(flipped).then("espn_home_id").otherwise("espn_away_id").alias("espn_away_id"),
    )
    pairs = pl.concat(
        [
            joined.select(
                pl.col("ncaa_home_id").alias("ncaa"),
                pl.col("espn_home_id").alias("espn"),
            ),
            joined.select(
                pl.col("ncaa_away_id").alias("ncaa"),
                pl.col("espn_away_id").alias("espn"),
            ),
        ]
    ).drop_nulls()
    return (
        pairs.group_by("ncaa", "espn")
        .agg(pl.len().alias("n"))
        .with_columns(
            pl.col("n").sum().over("ncaa").alias("total"),
            pl.col("n").rank("dense", descending=True).over("ncaa").alias("rank"),
        )
        .filter(pl.col("rank") == 1)
        .drop("rank")
    )


def _as_map(votes: pl.DataFrame, min_votes: int, min_share: float) -> "dict[str, str]":
    """``ncaa -> espn`` for the teams whose leading id has that many votes and that share of them."""
    kept = votes.filter(
        (pl.col("n") >= min_votes) & (pl.col("n") / pl.col("total") >= min_share)
    )
    return dict(kept.select("ncaa", "espn").iter_rows())


def _drop_contradicted(matched: pl.DataFrame, espn: pl.DataFrame):
    """``(score matches the team map agrees with, team map)``.

    A game whose score equals another game's of that day is matched to the wrong one, and its two votes can
    cost a team its place in the map. Each pass drops the matches in which a mapped team isn't playing, and
    those in which a team isn't playing going by the id most of its own games have (3 votes or more), unless
    the other team is.
    """

    def playing(side: str, ids: "dict[str, str]") -> pl.Expr:
        known = pl.col(side).replace_strict(ids, default=None, return_dtype=pl.Utf8)
        return known.eq(pl.col("espn_home_id")) | known.eq(pl.col("espn_away_id"))  # null for an unknown team

    def absent(side: str, ids: "dict[str, str]") -> pl.Expr:
        return playing(side, ids).not_().fill_null(False)

    while True:
        votes = _team_votes(matched, espn)
        team_map = _as_map(votes, min_votes=2, min_share=0.9)
        leading = _as_map(votes, min_votes=3, min_share=0.51)
        kept = (
            matched.join(
                espn.select("espn_game_id", "espn_home_id", "espn_away_id"), on="espn_game_id"
            )
            .filter(
                ~absent("ncaa_home_id", team_map)
                & ~absent("ncaa_away_id", team_map)
                & (
                    playing("ncaa_home_id", leading).fill_null(False)
                    | playing("ncaa_away_id", leading).fill_null(False)
                    | ~(absent("ncaa_home_id", leading) | absent("ncaa_away_id", leading))
                )
            )
            .select(matched.columns)
        )
        if kept.height == matched.height:
            return matched, team_map
        matched = kept


def _listed_twice(root: Path, ncaa: pl.DataFrame) -> "list[str]":
    """The empty copies of games the site lists under two contest ids (Florida State's of 2020).

    Two contests with the same teams on the same day would both claim the ESPN game and lose it. The copy
    whose saved page holds the plays keeps it.
    """

    def plays(contest_id: str) -> int:
        path = root / "mfb" / "json" / f"{contest_id}.json.gz"
        return len(json.loads(gzip.decompress(path.read_bytes())).get("pbp") or []) if path.is_file() else 0

    twins = (
        ncaa.drop_nulls(["ncaa_home_id", "ncaa_away_id"])
        .group_by("game_date", "ncaa_home_id", "ncaa_away_id")
        .agg("contest_id")
        .filter(pl.col("contest_id").list.len() > 1)
        .get_column("contest_id")
        .to_list()
    )
    empty: "list[str]" = []
    for ids in twins:
        without = [c for c in ids if not plays(c)]
        if len(ids) - len(without) == 1:
            empty += without
    return empty


def build_season_xwalk(
    root: Path, academic_year: int, espn: Optional[pl.DataFrame] = None
):
    """Returns (xwalk_frame, team_map). xwalk: contest_id / espn_game_id / match_method."""
    out_schema = {
        "contest_id": pl.Utf8,
        "espn_game_id": pl.Utf8,
        "match_method": pl.Utf8,
    }
    ncaa = ncaa_schedule_side(root, academic_year)
    if ncaa.height == 0:
        return pl.DataFrame(schema=out_schema), {}
    espn = espn if espn is not None else espn_schedule_side(academic_year)
    if espn.height == 0:
        return (
            ncaa.select(
                "contest_id",
                pl.lit(None, dtype=pl.Utf8).alias("espn_game_id"),
                pl.lit(None, dtype=pl.Utf8).alias("match_method"),
            ),
            {},
        )
    espn = _with_games(espn, load_gap_games(root, academic_year))

    windowed = pl.concat(
        [espn.with_columns(pl.col("game_date") + pl.duration(days=d)) for d in (-1, 1)]
    )
    score_lo = pl.min_horizontal("home_points", "away_points").alias("score_lo")
    score_hi = pl.max_horizontal("home_points", "away_points").alias("score_hi")
    _SCORE = ["game_date", "home_points", "away_points"]
    _SPAIR = ["game_date", "score_lo", "score_hi"]

    copies = _listed_twice(root, ncaa)
    everything, ncaa = ncaa, ncaa.filter(~pl.col("contest_id").is_in(copies))
    pending = ncaa
    matched: List[pl.DataFrame] = []

    def run_tier(method: str, keys: List[str], lookup: pl.DataFrame, extra=()):
        nonlocal pending
        if pending.height == 0:
            return
        prepared = pending.with_columns(*extra) if extra else pending
        hit, pending_new = _apply_tier(
            prepared, _unambiguous(lookup, keys), keys, method
        )
        if hit.height:
            matched.append(hit.select("contest_id", "espn_game_id", "match_method"))
        pending = pending_new.select(ncaa.columns)

    # --- pass 1: score tiers (no team ids needed) ---------------------------
    run_tier("score_exact", _SCORE, espn)
    run_tier("score_window", _SCORE, windowed)
    run_tier(
        "score_pair",
        _SPAIR,
        espn.with_columns(score_lo, score_hi),
        (score_lo, score_hi),
    )

    # --- pass 2: vote the team map, dropping the score matches it contradicts -
    team_map: "dict[str, str]" = {}
    if matched:
        score_matched, team_map = _drop_contradicted(
            pl.concat(matched).join(ncaa, on="contest_id"), espn
        )
        matched = [score_matched.select("contest_id", "espn_game_id", "match_method")]
        pending = ncaa.join(score_matched, on="contest_id", how="anti")

    # --- pass 3: the twins' id tiers, using the voted map --------------------
    if team_map and pending.height:
        mapper = pl.DataFrame(
            {"ncaa": list(team_map.keys()), "espn": list(team_map.values())}
        )
        pending = pending.join(
            mapper.rename({"ncaa": "ncaa_home_id", "espn": "home_espn_team_id"}),
            on="ncaa_home_id",
            how="left",
        ).join(
            mapper.rename({"ncaa": "ncaa_away_id", "espn": "away_espn_team_id"}),
            on="ncaa_away_id",
            how="left",
        )
        base_cols = [*ncaa.columns, "home_espn_team_id", "away_espn_team_id"]
        espn_ids = espn.rename(
            {"espn_home_id": "home_espn_team_id", "espn_away_id": "away_espn_team_id"}
        )
        windowed_ids = pl.concat(
            [
                espn_ids.with_columns(pl.col("game_date") + pl.duration(days=d))
                for d in (-1, 1)
            ]
        )
        team_lo = pl.min_horizontal("home_espn_team_id", "away_espn_team_id").alias(
            "team_lo"
        )
        team_hi = pl.max_horizontal("home_espn_team_id", "away_espn_team_id").alias(
            "team_hi"
        )
        espn_long = pl.concat(
            [
                espn_ids.select(
                    "espn_game_id",
                    "game_date",
                    pl.col(side).alias("espn_team_id"),
                    score_lo,
                    score_hi,
                )
                for side in ("home_espn_team_id", "away_espn_team_id")
            ]
        )
        _EXACT = ["game_date", "home_espn_team_id", "away_espn_team_id"]
        _PAIR = ["game_date", "team_lo", "team_hi"]
        _SINGLE = ["game_date", "espn_team_id"]
        _FINAL = ["score_lo", "score_hi"]

        def within(days: int, frame: pl.DataFrame) -> pl.DataFrame:
            return pl.concat(
                [frame.with_columns(pl.col("game_date") + pl.duration(days=d)) for d in range(-days, days + 1)]
            )

        def run_id_tier(method, keys, lookup, extra=()):
            nonlocal pending
            if pending.height == 0:
                return
            prepared = pending.with_columns(*extra) if extra else pending
            hit, pending_new = _apply_tier(
                prepared, _unambiguous(lookup, keys), keys, method
            )
            if hit.height:
                matched.append(hit.select("contest_id", "espn_game_id", "match_method"))
            pending = pending_new.select(base_cols)

        run_id_tier("exact", _EXACT, espn_ids)
        run_id_tier("date_window", _EXACT, windowed_ids)
        run_id_tier(
            "unordered_pair",
            _PAIR,
            espn_ids.with_columns(team_lo, team_hi),
            (team_lo, team_hi),
        )
        run_id_tier(
            "single_team",
            _SINGLE,
            espn_long,
            (
                pl.coalesce("home_espn_team_id", "away_espn_team_id").alias(
                    "espn_team_id"
                ),
            ),
        )
        # these two look days around a game: one already matched is not offered again, or a contest listed a second
        # time would claim it and the collision rule below would take it from both
        taken = pl.concat(matched).get_column("espn_game_id") if matched else pl.Series([], dtype=pl.Utf8)
        free_ids = espn_ids.filter(~pl.col("espn_game_id").is_in(taken.implode()))
        run_id_tier(
            "pair_window",
            _PAIR + _FINAL,
            within(3, free_ids.with_columns(team_lo, team_hi, score_lo, score_hi)),
            (team_lo, team_hi, score_lo, score_hi),
        )
        # with both teams known, one of them in another game of that score is not this one
        one_known = (
            pl.when(pl.col("home_espn_team_id").is_null() | pl.col("away_espn_team_id").is_null())
            .then(pl.coalesce("home_espn_team_id", "away_espn_team_id"))
            .alias("espn_team_id")
        )
        run_id_tier(
            "single_team_window",
            _SINGLE + _FINAL,
            within(1, espn_long.filter(~pl.col("espn_game_id").is_in(taken.implode()))),
            (one_known, score_lo, score_hi),
        )

    unmatched = pl.concat(
        [pending.select("contest_id"), everything.filter(pl.col("contest_id").is_in(copies)).select("contest_id")]
    ).select(
        "contest_id",
        pl.lit(None, dtype=pl.Utf8).alias("espn_game_id"),
        pl.lit(None, dtype=pl.Utf8).alias("match_method"),
    )
    result = pl.concat([*matched, unmatched]) if matched else unmatched

    # One ESPN game belongs to one contest; a collision voids both claimants.
    contested = (
        result.drop_nulls("espn_game_id")
        .group_by("espn_game_id")
        .agg(pl.len().alias("n"))
        .filter(pl.col("n") > 1)
        .get_column("espn_game_id")
        .to_list()
    )
    if contested:
        clash = pl.col("espn_game_id").is_in(contested)
        result = result.with_columns(
            pl.when(clash)
            .then(None)
            .otherwise(pl.col("espn_game_id"))
            .alias("espn_game_id"),
            pl.when(clash)
            .then(None)
            .otherwise(pl.col("match_method"))
            .alias("match_method"),
        )
    return result.sort("contest_id"), team_map


def fill_gaps(
    root: Path, academic_year: int, frame: pl.DataFrame, espn: pl.DataFrame, scoreboard=scoreboard_games
) -> int:
    """Look the unmatched contests of ``frame`` up on ESPN's scoreboards; returns how many games were added."""
    unmatched = frame.filter(pl.col("espn_game_id").is_null()).join(
        ncaa_schedule_side(root, academic_year), on="contest_id"
    )
    dates = unmatched.get_column("game_date").drop_nulls().unique().to_list()
    if not dates:
        return 0
    found = scoreboard(dates).join(espn, on="espn_game_id", how="anti")
    matched, _ = build_season_xwalk(root, academic_year, espn=_with_games(espn, found))
    return add_gap_games(root, academic_year, found.join(matched, on="espn_game_id", how="semi"))


def write_season_xwalk(root: Path, academic_year: int, frame: pl.DataFrame) -> Path:
    path = xwalk_path(root, academic_year)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(frame.to_dicts()), encoding="utf-8")
    tmp.replace(path)
    return path


def merge_team_map(root: Path, team_map: "dict[str, str]") -> Path:
    """Merge this season's voted map into the cumulative file (existing wins on conflict)."""
    path = team_map_path(root)
    existing: "dict[str, str]" = {}
    if path.is_file():
        existing = json.loads(path.read_text(encoding="utf-8"))
    merged = {**team_map, **existing}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(dict(sorted(merged.items())), indent=0, sort_keys=True),
        encoding="utf-8",
    )
    return path


def load_espn_game_index(root: Path, academic_year: int) -> "dict[str, str]":
    """``{contest_id: espn_game_id}`` for one season -- pure offline read."""
    path = xwalk_path(Path(root), academic_year)
    if not path.is_file():
        return {}
    rows = json.loads(path.read_text(encoding="utf-8"))
    return {r["contest_id"]: r["espn_game_id"] for r in rows if r.get("espn_game_id")}


def main(argv: "list[str] | None" = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--academic-year", type=int, default=None)
    ap.add_argument("--all", action="store_true", help="build every academic year from 2014 through the current one")
    ap.add_argument("--root", default=str(REPO_ROOT))
    ap.add_argument(
        "--fetch-gaps",
        action="store_true",
        help="look unmatched contests up on ESPN's daily scoreboards and keep the games found",
    )
    from ncaa_mfb_raw_scrape import coverage_years

    args = ap.parse_args(argv)
    root = Path(args.root)
    years = coverage_years() if args.all else [args.academic_year]
    if years == [None]:
        ap.error("--academic-year or --all required")
    for ay in years:
        espn = espn_schedule_side(ay)
        if espn.height == 0 and load_espn_game_index(root, ay):
            print(f"ay{ay}: the schedule release has no rows; kept the ids of the last run", flush=True)
            continue
        frame, team_map = build_season_xwalk(root, ay, espn=espn)
        if args.fetch_gaps and espn.height and fill_gaps(root, ay, frame, espn):
            frame, team_map = build_season_xwalk(root, ay, espn=espn)
        write_season_xwalk(root, ay, frame)
        merge_team_map(root, team_map)
        n = frame.height
        hit = frame.get_column("espn_game_id").is_not_null().sum() if n else 0
        by = (
            frame.drop_nulls("match_method")
            .group_by("match_method")
            .agg(pl.len())
            .to_dicts()
            if n
            else []
        )
        print(f"ay{ay}: {hit}/{n} matched  {by}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
