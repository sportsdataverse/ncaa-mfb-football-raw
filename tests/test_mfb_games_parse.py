"""Stage 03 on saved stats.ncaa.org pages: bundle in, parsed game JSON out. Offline."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import ncaa_mfb_03_games_parse as stage
import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def _parse(root: Path, contest_id: str, play_by_play: str) -> dict:
    raw = root / "mfb" / "raw" / "2026" / f"{contest_id}.json.gz"
    raw.parent.mkdir(parents=True)
    with gzip.open(raw, "wt", encoding="utf-8") as fh:
        json.dump({"play_by_play": play_by_play}, fh)
    assert stage.parse_contest((str(root), contest_id, 2026, {}, {}, {}, False)) == (contest_id, "parsed")
    with gzip.open(stage.parsed_path(root, contest_id), "rt", encoding="utf-8") as fh:
        return json.load(fh)


@pytest.mark.parametrize("contest_id", ["5336803", "5361446", "5362431", "5362535", "5362546"])
def test_player_defense_agrees_with_the_plays(tmp_path, contest_id) -> None:
    html = (FIXTURES / f"mfb_pbp_{contest_id}.html").read_text(encoding="utf-8")
    game = _parse(tmp_path, contest_id, html)
    rows = game["player_defense"]
    assert rows and {r["contest_id"] for r in rows} == {contest_id}
    assert len({r["team"] for r in rows}) == 2
    assert len({(r["team"], r["player"]) for r in rows}) == len(rows)
    sacks = [p for p in game["pbp"] if "sacked" in (p["play_text"] or "") and "NO PLAY" not in p["play_text"].upper()]
    assert sum(r["sacks"] for r in rows) == len(sacks)


def test_a_game_without_plays_has_an_empty_table(tmp_path) -> None:
    html = (FIXTURES / "689170_play_by_play_empty.html").read_text(encoding="utf-8")
    game = _parse(tmp_path, "689170", html)
    assert game["pbp"] == [] and game["player_defense"] == []
