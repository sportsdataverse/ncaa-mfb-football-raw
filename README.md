# **ncaa-mfb-football-raw** <a href='https://py.sportsdataverse.org'><img alt="sportsdataverse-py logo" src='https://raw.githubusercontent.com/sportsdataverse/sportsdataverse-py/main/docs/static/img/sdv-py-logo.png' align="right" width="20%" min-width="100px"/></a>

**Saved stats.ncaa.org pages for NCAA Division I football, FBS and FCS, fall 2013 to the current season.**

<!-- badges: start -->

[![tests](https://img.shields.io/github/actions/workflow/status/sportsdataverse/ncaa-mfb-football-raw/tests.yml?branch=main&label=tests&logo=github&style=for-the-badge)](https://github.com/sportsdataverse/ncaa-mfb-football-raw/actions/workflows/tests.yml?query=branch%3Amain)
[![orphan scripts](https://img.shields.io/github/actions/workflow/status/sportsdataverse/ncaa-mfb-football-raw/orphan_scripts.yml?branch=main&label=orphan%20scripts&logo=github&style=for-the-badge)](https://github.com/sportsdataverse/ncaa-mfb-football-raw/actions/workflows/orphan_scripts.yml?query=branch%3Amain)
[![data trigger](https://img.shields.io/github/actions/workflow/status/sportsdataverse/ncaa-mfb-football-raw/ncaa_mfb_data_trigger.yml?branch=main&label=data%20trigger&logo=github&style=for-the-badge)](https://github.com/sportsdataverse/ncaa-mfb-football-raw/actions/workflows/ncaa_mfb_data_trigger.yml?query=branch%3Amain)
[![License: CC BY 4.0](https://img.shields.io/badge/License-CC%20BY%204.0-blue.svg?style=for-the-badge)](https://github.com/sportsdataverse/ncaa-mfb-football-raw/blob/main/LICENSE)
[![Contributors](https://img.shields.io/github/contributors/sportsdataverse/ncaa-mfb-football-raw?style=for-the-badge)](https://github.com/sportsdataverse/ncaa-mfb-football-raw/graphs/contributors)
[![GitHub stars](https://img.shields.io/github/stars/sportsdataverse/ncaa-mfb-football-raw?logo=github&style=for-the-badge)](https://github.com/sportsdataverse/ncaa-mfb-football-raw)
[![X Follow](https://img.shields.io/twitter/follow/SportsDataverse?color=blue&label=%40SportsDataverse&logo=x&style=for-the-badge)](https://x.com/SportsDataverse)

<!-- badges: end -->

Six pages per game (play-by-play, box score, team stats, individual stats, drives and officials) are saved as they were
served, then parsed into one JSON file per game. This repository stops there. Season tables and releases are built in
[`ncaa-mfb-football-data`](https://github.com/sportsdataverse/ncaa-mfb-football-data), and the finished tables are
[release files](https://github.com/sportsdataverse/sportsdataverse-data/releases). To load data, start there, or with
[`sportsdataverse-py`](https://py.sportsdataverse.org) or [`cfbfastR`](https://cfbfastR.sportsdataverse.org).

It is an unofficial copy. A few games have no play-by-play on the site, so a season can be short of its schedule.

## **Pipeline diagram**

```mermaid
flowchart LR
  S[stats.ncaa.org] -->|01 schedules| T[mfb/teams and<br/>mfb/schedules pages]
  S -->|04 rosters| R[mfb/rosters pages]
  T -->|02 games| W[mfb/raw<br/>six pages per game]
  W -->|03 parse| J[mfb/json<br/>one file per game]
  T -->|05 datasets| P[season Parquet<br/>teams, schedules, rosters]
  R -->|05 datasets| P
  E[ESPN releases] -->|06 and 07 crosswalks| X[mfb/xwalk<br/>ESPN ids]
  X --> J
  J --> D[ncaa-mfb-football-data]
  P --> D
  D -->|release upload| O[sportsdataverse-data releases]
```

## **What it produces**

| Stage | What it saves | Path |
|---|---|---|
| `ncaa_mfb_01_schedules_scrape.py` | Team lists and team schedule pages, which name every game | `mfb/teams/html/`, `mfb/schedules/html/{year}/` |
| `ncaa_mfb_02_games_scrape.py` | The six pages of each game, in one file | `mfb/raw/{year}/{contest_id}.json.gz` |
| `ncaa_mfb_03_games_parse.py` | The parsed game | `mfb/json/{contest_id}.json.gz` |
| `ncaa_mfb_04_rosters_scrape.py` | Team roster pages | `mfb/rosters/html/{year}/` |
| `ncaa_mfb_05_datasets_build.py` | Season tables of teams, schedules and rosters, with no requests | `mfb/{teams,schedules,rosters}/parquet/` |
| `ncaa_mfb_06_xwalk_build.py` | NCAA game id to ESPN game id, and a team id map | `mfb/xwalk/espn_game_id/{year}.json` |
| `ncaa_mfb_07_player_xwalk_build.py` | NCAA player id to ESPN athlete id | `mfb/xwalk/espn_athlete_id/{year}.json` |

- **`{year}` is the ending school year**, as the site counts it: `2026` is the fall 2025 season. The releases use the
  year the season starts in, so the same season is `2025` there. A parsed game carries both (`academic_year` and
  `season`).
- Parsed games sit in one folder with no season level, because `contest_id` is unique across seasons.
- A parsed game holds `teams`, `pbp`, `drives`, `drive_titles`, `linescore`, `scoring_summary`, `team_stats`,
  `player_stats` and `officials`.
- The site has no participation page for football. The closest thing is the individual stats page, which lists players
  credited with a stat.
- `mfb/pages/` holds other pages of the site (team, player, ranking and report pages). The stages here don't read them.
- `d23/` holds pages for some Division II and III seasons. Nothing here parses or publishes them yet.

### **Ids**

`contest_id`, `team_id` and `player_id` are stats.ncaa.org ids, stored as text. `team_id` and `player_id` change every
season, so join seasons on the ESPN ids or on names.

## **Usage**

### **Read a saved game**

```python
import gzip
import json

import requests

base = "https://raw.githubusercontent.com/sportsdataverse/ncaa-mfb-football-raw/main/mfb"
game = json.loads(gzip.decompress(requests.get(f"{base}/json/6386278.json.gz", timeout=30).content))
[team["team"] for team in game["teams"]]  # ['Butler', 'Hanover']
len(game["pbp"])  # 179
```

Season tables are Parquet:

```python
import io

import polars as pl

games = pl.read_parquet(io.BytesIO(requests.get(f"{base}/schedules/parquet/2026.parquet", timeout=30).content))
games.shape  # (3314, 13), one row per team and game of fall 2025
```

### **Run the capture**

The parse and table stages need no network or credentials, and the crosswalk stages read only a release file. The
capture stages need a proxy service in the United States. Read [docs/CAPTURE.md](docs/CAPTURE.md) before starting one:
the site blocks fast or repeated requests, and the limit is shared by every job running at once.

```sh
uv sync --frozen --all-extras --all-groups            # once

export NCAA_VENDOR=decodo_patchright                  # a service set up in canary_vendors.toml
bash scripts/run_02_games.sh --academic-year 2026 --division 11 --max-contests 25   # a small capture to start with
bash scripts/run_03_parse.sh --academic-year 2026     # parse saved pages that have no JSON yet
bash scripts/run_07_player_xwalk.sh --seasons 2026 --dry-run   # ESPN match rates, writes nothing
```

### Run order

A whole season. The capture stages run once per division, 11 for FBS and 12 for FCS:

```sh
for d in 11 12; do
  bash scripts/run_01_schedules.sh --academic-year 2026 --division $d
  bash scripts/run_04_rosters.sh --academic-year 2026 --division $d
  bash scripts/run_02_games.sh --academic-year 2026 --division $d --max-contests 200   # repeat until it finds 0 new
done
bash scripts/run_05_datasets.sh --academic-year 2026
bash scripts/run_06_xwalk.sh --academic-year 2026
bash scripts/run_07_player_xwalk.sh --seasons 2026
bash scripts/run_03_parse.sh --academic-year 2026 --force   # last, and again for every game, to add the ESPN game ids
```

Pages already saved are skipped, so any stage can be run again after it stops. [RUNBOOK.md](RUNBOOK.md) has the flags
and resume rules of each stage.

## **Repository layout**

<!-- BEGIN GENERATED: layout -->

```
ncaa-mfb-football-raw/
├── d23/
│   └── mfb/
├── docs/   # explainers, model reports and dataset docs
├── logs/   # per-run logs (gitignored where large)
├── mfb/
│   ├── json/
│   ├── pages/
│   ├── raw/
│   ├── rosters/
│   ├── schedules/
│   ├── teams/
│   └── xwalk/
├── python/   # Python pipeline stages, numbered in build order
│   ├── ncaa_mfb_raw_scrape/
│   ├── ncaa_mfb_01_schedules_scrape.py
│   ├── ncaa_mfb_02_games_scrape.py
│   ├── ncaa_mfb_03_games_parse.py
│   ├── ncaa_mfb_04_rosters_scrape.py
│   ├── ncaa_mfb_05_datasets_build.py
│   ├── ncaa_mfb_06_xwalk_build.py
│   └── ncaa_mfb_07_player_xwalk_build.py
├── scripts/   # bash drivers (the daily/weekly entry points)
│   ├── _env.sh
│   ├── _venv.sh
│   ├── daily_mfb_scraper.sh
│   ├── run_01_schedules.sh
│   ├── run_02_games.sh
│   ├── run_03_parse.sh
│   ├── run_04_rosters.sh
│   ├── run_05_datasets.sh
│   ├── run_06_xwalk.sh
│   ├── run_07_player_xwalk.sh
│   ├── run_backfill_all.sh
│   └── run_mfb_capture.sh
└── tests/   # test suite
    ├── fixtures/
    ├── test_mfb_capture.py
    ├── test_mfb_cfbfastr.py
    ├── test_mfb_datasets.py
    ├── test_mfb_discover.py
    ├── test_mfb_parse.py
    ├── test_mfb_stages.py
    └── test_mfb_xwalk.py
```

<!-- END GENERATED: layout -->

## **Reports & explainers**

- [Running a capture](docs/CAPTURE.md): the safe rate, proxy setup, the daily run, backfills and known gaps.
- [Runbook](RUNBOOK.md): every stage, its launcher and how it resumes.

<!-- BEGIN GENERATED: reports -->

| Report | What it is | Last updated |
|---|---|---|
| [NCAA Men's Football (MFB) play-by-play — design + plan](docs/DESIGN.md) | explainer | 2026-12-25 |

<!-- END GENERATED: reports -->

## **Automation & status**

In season, `scripts/daily_mfb_scraper.sh` runs on a server once a day, commits as
"MFB Raw Update (Start: YYYY End: YYYY)" and pushes. Every push to `main` starts the data trigger workflow, which asks
`ncaa-mfb-football-data` to rebuild and publish. Put `[skip ci]` in the commit message when a push changes no data.

<!-- BEGIN GENERATED: status -->

| workflow | schedule | last run |
|---|---|---|
| [![ncaa_mfb_data_trigger.yml](https://github.com/sportsdataverse/ncaa-mfb-football-raw/actions/workflows/ncaa_mfb_data_trigger.yml/badge.svg)](https://github.com/sportsdataverse/ncaa-mfb-football-raw/actions/workflows/ncaa_mfb_data_trigger.yml) | on push / dispatch | 2026-12-25 |
| [![orphan_scripts.yml](https://github.com/sportsdataverse/ncaa-mfb-football-raw/actions/workflows/orphan_scripts.yml/badge.svg)](https://github.com/sportsdataverse/ncaa-mfb-football-raw/actions/workflows/orphan_scripts.yml) | on push / PR / dispatch | 2026-12-25 |
| [![tests.yml](https://github.com/sportsdataverse/ncaa-mfb-football-raw/actions/workflows/tests.yml/badge.svg)](https://github.com/sportsdataverse/ncaa-mfb-football-raw/actions/workflows/tests.yml) | on push / PR / dispatch | 2026-12-25 |

| release tag | assets | size | last publish |
|---|---:|---:|---|
| [`ncaa_mfb_pbp`](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/ncaa_mfb_pbp) | 46 | 439.8 MB | 2026-12-25 |
| [`ncaa_mfb_pbp_cfbfastr`](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/ncaa_mfb_pbp_cfbfastr) | 46 | 1,789.3 MB | 2026-12-25 |
| [`ncaa_mfb_player_stats`](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/ncaa_mfb_player_stats) | 46 | 36.7 MB | 2026-12-25 |
| [`ncaa_mfb_rosters`](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/ncaa_mfb_rosters) | 46 | 20.8 MB | 2026-10-27 |

<!-- END GENERATED: status -->

## **Consumers**

[`ncaa-mfb-football-data`](https://github.com/sportsdataverse/ncaa-mfb-football-data) reads this tree and publishes the
releases.

Related repositories:

- [ncaa-mfb-football-data (builds and publishes)](https://github.com/sportsdataverse/ncaa-mfb-football-data)
- [cfbfastR-cfb-raw (raw ESPN college football files)](https://github.com/sportsdataverse/cfbfastR-cfb-raw)
- [sportsdataverse-data (holds the release files)](https://github.com/sportsdataverse/sportsdataverse-data)
- [sportsdataverse-py (Python package, and the parser these stages call)](https://github.com/sportsdataverse/sportsdataverse-py)

## **Stage inventory**

Every numbered stage in `python/`. Each is a thin wrapper over `python/ncaa_mfb_raw_scrape/`:

- `python/ncaa_mfb_01_schedules_scrape.py`
- `python/ncaa_mfb_02_games_scrape.py`
- `python/ncaa_mfb_03_games_parse.py`
- `python/ncaa_mfb_04_rosters_scrape.py`
- `python/ncaa_mfb_05_datasets_build.py`
- `python/ncaa_mfb_06_xwalk_build.py`
- `python/ncaa_mfb_07_player_xwalk_build.py`

## **Maintainer setup**

```sh
uv sync --frozen --all-extras --all-groups
uv run --no-sync pytest -q                       # offline
uv run --no-sync ruff check python tests
(for f in scripts/*.sh; do bash -n "$f" || exit 1; done)
```

Fixes to the transport or the play parser go in `sportsdataverse-py`, then `uv lock --upgrade-package sportsdataverse`
here.

## **The SportsDataverse**

`ncaa-mfb-football-raw` is part of the [SportsDataverse](https://sportsdataverse.org/), a set of
open-source packages for sports data. It holds the saved pages behind the `ncaa_mfb_*` releases.

| Package | Sport / Scope |
|---|---|
| [**cfbfastR**](https://cfbfastR.sportsdataverse.org/) | College football |
| [**hoopR**](https://hoopR.sportsdataverse.org/) | Men's basketball (NBA and NCAA) |
| [**wehoop**](https://wehoop.sportsdataverse.org/) | Women's basketball (WNBA and NCAA) |
| [**fastRhockey**](https://fastRhockey.sportsdataverse.org/) | Hockey (NHL and PWHL) |
| [**baseballr**](https://billpetti.github.io/baseballr/) | Baseball (MLB, MiLB, NCAA) |
| [**softballR**](https://github.com/sportsdataverse/softballR) | College softball |
| [**oddsapiR**](https://oddsapiR.sportsdataverse.org/) | Sports betting odds |
| [**recruitR**](https://recruitR.sportsdataverse.org/) | College football recruiting |
| [**usfootballR**](https://usfootballR.sportsdataverse.org/) | US soccer |
| [**cfbseedR**](https://cfbseedR.sportsdataverse.org/) · [**cfb4th**](https://cfb4th.sportsdataverse.org/) | CFB playoff simulation · fourth-down decisions |
| [**cfbplotR**](https://cfbplotR.sportsdataverse.org/) · [**sdvplotR**](https://sdvplotR.sportsdataverse.org/) · [**sportyR**](https://sportyR.sportsdataverse.org/) | Logos, colors, tables · playing surfaces |
| [**sportsdataverse-R**](https://r.sportsdataverse.org/) | Umbrella R metapackage |
| [**sportsdataverse-py**](https://py.sportsdataverse.org/) · [**sportsdataverse.js**](https://js.sportsdataverse.org/) | Python and Node.js |

See the full ecosystem at [sportsdataverse.org](https://sportsdataverse.org/).

## **Follow the [SportsDataverse](https://x.com/SportsDataverse) on X and star this repo**

[![X Follow](https://img.shields.io/twitter/follow/SportsDataverse?color=blue&label=%40SportsDataverse&logo=x&style=for-the-badge)](https://x.com/SportsDataverse)

[![GitHub stars](https://img.shields.io/github/stars/sportsdataverse/ncaa-mfb-football-raw.svg?color=eee&logo=github&style=for-the-badge&label=Star%20ncaa--mfb--football--raw&maxAge=2592000)](https://github.com/sportsdataverse/ncaa-mfb-football-raw)

## **Our Authors**

- [Saiem Gilani](https://x.com/saiemgilani)
  <a href="https://x.com/saiemgilani" target="blank"><img src="https://img.shields.io/twitter/follow/saiemgilani?color=blue&label=%40saiemgilani&logo=x&style=for-the-badge" alt="@saiemgilani" /></a>
  <a href="https://github.com/saiemgilani" target="blank"><img src="https://img.shields.io/github/followers/saiemgilani?color=eee&logo=Github&style=for-the-badge" alt="@saiemgilani" /></a>

## **Citations**

To cite this data in publications, please use:

```bibtex
@misc{ncaa_mfb_football_raw,
  author = {Gilani, Saiem},
  title = {ncaa-mfb-football-raw: raw NCAA football pages for the SportsDataverse},
  url = {https://github.com/sportsdataverse/ncaa-mfb-football-raw},
  year = {2026}
}
```

## **License**

The data in this repository and its releases is licensed under the [Creative Commons Attribution 4.0 International license (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/); see [LICENSE](LICENSE). You may share and adapt SportsDataverse's part of it for any purpose, including commercially, as long as you give credit. Suggested credit: "Data: SportsDataverse (sportsdataverse.org), CC BY 4.0."

The license covers SportsDataverse's rights in the data: how it was collected, cleaned, joined and modeled. It doesn't grant rights a source holds itself, such as league or team names and logos or a provider's own terms, and it doesn't cover betting lines or odds that appear in the data.

How this applies to private research, commercial use and upstream providers' terms: see [DATA-USE.md](https://github.com/sportsdataverse/sportsdataverse-data/blob/main/DATA-USE.md).
