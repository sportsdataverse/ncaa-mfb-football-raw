"""Stage 06: finals for the score-less early schedules, and the NCAA to ESPN game match."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import ncaa_mfb_06_xwalk_build as xw
import polars as pl

FIXTURES = Path(__file__).parent / "fixtures"


def test_schedule_side_fills_scores_from_bundles(tmp_path) -> None:
    sched = tmp_path / "mfb" / "schedules" / "parquet"
    sched.mkdir(parents=True)
    pl.DataFrame(
        {
            "team_id": ["10", "20"],
            "date": ["08/29/2013", "08/29/2013"],
            "opponent_id": ["20", "10"],
            "opponent": ["@ B", "A"],  # team 10 is AWAY
            "team_score": [None, None],
            "opponent_score": [None, None],
            "contest_id": ["1", "1"],
        },
        schema_overrides={"team_score": pl.Int64, "opponent_score": pl.Int64},
    ).write_parquet(sched / "2014.parquet")
    bundles = tmp_path / "mfb" / "json"
    bundles.mkdir(parents=True)
    teams = [
        {"ncaa_team_id": "10", "home_away": "away", "final": 7},
        {"ncaa_team_id": "20", "home_away": "home", "final": 38},
    ]
    (bundles / "1.json.gz").write_bytes(gzip.compress(json.dumps({"teams": teams}).encode()))

    row = xw.ncaa_schedule_side(tmp_path, 2014).row(0, named=True)
    assert (row["ncaa_home_id"], row["home_points"]) == ("20", 38)
    assert (row["ncaa_away_id"], row["away_points"]) == ("10", 7)


def _same_score_season(tmp_path):
    """The 2026 games of eight teams, and every ESPN game of those days with one of their scores."""
    real = json.loads((FIXTURES / "xwalk_same_score_2026.json").read_text())
    sched = tmp_path / "mfb" / "schedules" / "parquet"
    sched.mkdir(parents=True)
    pl.DataFrame(real["ncaa"], infer_schema_length=None).write_parquet(sched / "2027.parquet")
    espn = pl.DataFrame(real["espn"]).with_columns(pl.col("game_date").str.to_date())
    return real["expected"], espn


def test_another_game_with_the_same_score_is_not_the_match(tmp_path) -> None:
    """Army 21, Air Force 24 (Nov 7) has the score of a lower-division game of that day, which it took."""
    expected, espn = _same_score_season(tmp_path)
    frame, team_map = xw.build_season_xwalk(tmp_path, 2027, espn=espn)
    got = dict(frame.select("contest_id", "espn_game_id").iter_rows())

    assert got == expected
    assert got["6590942"] == "401862823"  # was 401907893, two other teams' game
    assert got["6600936"] == "401864525"  # Wyoming at Air Force was empty: neither team was in the map
    assert {team_map[t] for t in ("622246", "622261", "622204")} == {"2005", "2751", "2459"}


def test_a_neutral_site_flip_votes_by_score(tmp_path) -> None:
    """The December bowl has home and away swapped on ESPN: it still counts as Air Force playing as 2005."""
    _, espn = _same_score_season(tmp_path)
    ncaa = xw.ncaa_schedule_side(tmp_path, 2027).filter(pl.col("contest_id") == "6682442")
    votes = xw._team_votes(ncaa.with_columns(pl.lit("401874413").alias("espn_game_id")), espn)
    assert dict(votes.select("ncaa", "espn").iter_rows())["622246"] == "2005"
