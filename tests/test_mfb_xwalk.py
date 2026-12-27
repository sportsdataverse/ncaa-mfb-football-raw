"""Stage 06: finals for the score-less early schedules, and the NCAA to ESPN game match."""

from __future__ import annotations

import gzip
import json
from datetime import date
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


def _season(tmp_path, academic_year: int, *, gaps: bool = True):
    """Every game of a few teams in one season, and the ESPN games of those days with their teams or scores."""
    real = json.loads((FIXTURES / "xwalk_no_espn_id.json").read_text())[str(academic_year)]
    sched = tmp_path / "mfb" / "schedules" / "parquet"
    sched.mkdir(parents=True)
    pl.DataFrame(real["ncaa"], infer_schema_length=None).write_parquet(sched / f"{academic_year}.parquet")
    espn = _games(real["espn"])
    if gaps and real["gaps"]:
        assert xw.add_gap_games(tmp_path, academic_year, _games(real["gaps"])) == len(real["gaps"])
    return real, espn


def _games(rows: list) -> pl.DataFrame:
    schema = {**xw.GAP_SCHEMA, "game_date": pl.Utf8}
    return pl.DataFrame(rows, schema=schema).with_columns(pl.col("game_date").str.to_date())


def _matches(tmp_path, academic_year: int, espn: pl.DataFrame) -> dict:
    frame, _ = xw.build_season_xwalk(tmp_path, academic_year, espn=espn)
    return {c: (g, m) for c, g, m in frame.iter_rows()}


def test_a_night_game_at_a_neutral_site_is_found_on_the_next_utc_day(tmp_path) -> None:
    """Florida and Oklahoma (Dec 30, 2020): Dec 31 on ESPN, with home and away the other way round."""
    _, espn = _season(tmp_path, 2021)
    got = _matches(tmp_path, 2021, espn)
    assert got["1996505"][0] == "401256194"
    assert got["1994306"] == ("401237074", "pair_window")  # Alabama and Florida, SEC championship


def test_a_date_two_days_off_needs_both_teams_and_the_score(tmp_path) -> None:
    """The site lists Sacramento State at Nicholls on Aug 31, 2023; it was played on Sep 2."""
    _, espn = _season(tmp_path, 2024)
    assert _matches(tmp_path, 2024, espn)["3150919"] == ("401540285", "pair_window")
    # with another score it is another meeting of the two teams, not this one
    other = espn.with_columns(
        pl.when(pl.col("espn_game_id") == "401540285").then(99).otherwise("home_points").alias("home_points")
    )
    assert _matches(tmp_path, 2024, other)["3150919"] == (None, None)


def test_the_copy_with_the_plays_keeps_the_espn_game(tmp_path) -> None:
    """The site lists two of Florida State's 2020 games twice; one page of each has no plays."""
    _, espn = _season(tmp_path, 2021)
    assert _matches(tmp_path, 2021, espn)["1976169"] == (None, None)  # neither page saved yet: no telling

    bundles = tmp_path / "mfb" / "json"
    bundles.mkdir(parents=True)
    for contest_id, plays in {"1974084": 0, "1976169": 241, "1974197": 0, "1976934": 216}.items():
        (bundles / f"{contest_id}.json.gz").write_bytes(gzip.compress(json.dumps({"pbp": [{}] * plays}).encode()))
    got = _matches(tmp_path, 2021, espn)
    assert (got["1976169"][0], got["1974084"][0]) == ("401234563", None)
    assert (got["1976934"][0], got["1974197"][0]) == ("401238034", None)


def test_a_game_listed_again_days_later_does_not_cost_it_its_id(tmp_path) -> None:
    """The games of eight teams under a second contest id three days on: the first listing keeps the ESPN game."""
    expected, espn = _same_score_season(tmp_path)
    path = tmp_path / "mfb" / "schedules" / "parquet" / "2027.parquet"
    listed = pl.read_parquet(path)
    again = listed.with_columns(
        (pl.lit("9") + pl.col("contest_id")).alias("contest_id"),
        (pl.col("date").str.to_date("%m/%d/%Y") + pl.duration(days=3)).dt.strftime("%m/%d/%Y").alias("date"),
    )
    pl.concat([listed, again]).write_parquet(path)
    got = _matches(tmp_path, 2027, espn)
    assert {c: got[c][0] for c in expected} == expected


def test_a_known_opponent_in_no_game_is_not_overlooked(tmp_path) -> None:
    """With ESPN's Alabama and Florida game gone, neither team's next-day game of that score stands in for it."""
    _, espn = _season(tmp_path, 2021)
    title = espn.filter(pl.col("espn_game_id") == "401237074")
    stand_in = title.with_columns(espn_game_id=pl.lit("1"), espn_home_id=pl.lit("999999"))
    assert title.item(0, "espn_home_id") == "57"  # Florida's place is taken by a team that isn't playing
    got = _matches(tmp_path, 2021, pl.concat([espn.filter(pl.col("espn_game_id") != "401237074"), stand_in]))
    assert got["1994306"] == (None, None)


def test_an_empty_schedule_release_keeps_the_last_ids(tmp_path, monkeypatch) -> None:
    _, espn = _season(tmp_path, 2026)
    monkeypatch.setattr(xw, "espn_schedule_side", lambda ay: espn)
    assert xw.main(["--academic-year", "2026", "--root", str(tmp_path)]) == 0
    ids = xw.load_espn_game_index(tmp_path, 2026)
    monkeypatch.setattr(xw, "espn_schedule_side", lambda ay: pl.DataFrame())
    assert xw.main(["--academic-year", "2026", "--root", str(tmp_path)]) == 0
    assert ids and xw.load_espn_game_index(tmp_path, 2026) == ids


def test_a_wrong_score_match_does_not_void_the_right_one(tmp_path) -> None:
    """VMI beat Ferrum 42-7 the day ESPN (UTC) has Northwestern beating Western Illinois 42-7."""
    _, espn = _season(tmp_path, 2026)
    got = _matches(tmp_path, 2026, espn)
    assert got["6403984"][0] == "401752817"
    assert got["6409730"][0] == "401767587"


def test_every_game_of_the_fixture_gets_its_id(tmp_path) -> None:
    for academic_year in (2014, 2024, 2026):
        root = tmp_path / str(academic_year)
        real, espn = _season(root, academic_year)
        got = {c: g for c, (g, _) in _matches(root, academic_year, espn).items()}
        assert got == real["expected"]


def test_games_missing_from_the_schedule_release_come_from_the_scoreboards(tmp_path) -> None:
    """UT Martin's 2013 conference games are on ESPN and not in the release."""
    real, espn = _season(tmp_path, 2014, gaps=False)
    frame, _ = xw.build_season_xwalk(tmp_path, 2014, espn=espn)
    assert frame.filter(pl.col("contest_id") == "690074").item(0, "espn_game_id") is None

    gaps = _games(real["gaps"])
    asked = []

    def scoreboard(dates):
        asked.extend(dates)
        # a game of the same days that no contest needs is not kept
        return pl.concat([gaps, gaps.head(1).with_columns(espn_game_id=pl.lit("1"), home_points=pl.lit(3, pl.Int64))])

    assert xw.fill_gaps(tmp_path, 2014, frame, espn, scoreboard=scoreboard) == gaps.height
    assert date(2013, 9, 28) in asked
    assert set(xw.load_gap_games(tmp_path, 2014)["espn_game_id"]) == set(gaps["espn_game_id"])
    assert _matches(tmp_path, 2014, espn)["690074"][0] == "332712546"
    # a second look finds nothing new
    frame, _ = xw.build_season_xwalk(tmp_path, 2014, espn=espn)
    assert xw.fill_gaps(tmp_path, 2014, frame, espn, scoreboard=scoreboard) == 0


def test_scoreboard_games_keeps_finished_games_once(monkeypatch) -> None:
    import sportsdataverse.cfb as cfb

    def board(dates, groups):
        # two rows of ESPN's FCS scoreboard for Oct 5, 2013, as espn_cfb_schedule returns them
        rows = {
            "game_id": [332780070, 332782127],
            "start_date": ["2013-10-05T21:00Z", "2013-10-05T15:00Z"],
            "status_type_completed": [True, groups == 81],
            "home_id": [70, 2127],
            "away_id": [278, 2822],
            "home_score": ["14", "28"],
            "away_score": ["61", "14"],
        }
        return pl.DataFrame(rows) if dates == 20131005 else pl.DataFrame()

    monkeypatch.setattr(cfb, "espn_cfb_schedule", board)
    got = xw.scoreboard_games([date(2013, 10, 5)])
    assert got.rows() == [
        ("332780070", date(2013, 10, 5), "70", "278", 14, 61),
        ("332782127", date(2013, 10, 5), "2127", "2822", 28, 14),
    ]
