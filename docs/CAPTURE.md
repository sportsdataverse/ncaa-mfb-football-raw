# Running a capture

How to fetch new pages from stats.ncaa.org without getting blocked. Parsing and building tables from pages already
saved needs none of this.

## Safe rate

- **Two to four workers in total, over everything that is running** (measured 2026-12-21). A nightly run, a backfill
  and a catch-up share one limit, and so do the basketball captures. The site allows about five new browser sessions a
  minute across all of them, however many proxies there are. At eight workers on 200 addresses, pages per refusal fell
  from about 20 to 2.5 within ten minutes.
- Requests must come from a residential address in the United States. Data center addresses get a 403 at once.
- A capture holds one browser session. Starting many in a row across proxies crashes the browser driver.
  `sportsdataverse-py` moves to an unused proxy, or a new session id, after a refusal.
- A run of failures stops the capture with exit code 1. Wait before starting again: a new run into a live block makes
  it longer. `run_backfill_all.sh` does not stop there: it goes on to the next division and season. Watch
  `logs/bf_*.log`, and stop it yourself when the captures fail.

## Proxies and credentials

Two ways to connect, and the capture needs one of them:

- `NCAA_VENDOR=<name>` uses that service from `canary_vendors.toml`, which git ignores. Copy
  `canary_vendors.toml.example` to start.
- Otherwise `scripts/_env.sh` builds `MFB_PROXY_POOL` from the proxy credentials in `.Renviron`.
- `run_backfill_all.sh` never uses `.Renviron`. It uses `decodo_patchright` from `canary_vendors.toml` unless you set
  `NCAA_VENDOR` to another service there.
- **Evomi is the backup to Decodo.** `NCAA_VENDOR=evomi` switches a run over once its entry is filled in. It passed the
  men's basketball service check on 2027-01-01 (20 of 20 pages, one run from a home connection) and has not been tried
  on football. More addresses do not raise the worker limit above.

Every launcher sources `scripts/_venv.sh`, which uses this repository's own `.venv` and syncs it to `uv.lock` first.
Set `PY=` to use another interpreter.

## Which script to run

| Script | What it does | Commits? |
|---|---|---|
| `scripts/daily_mfb_scraper.sh` | The daily run for the current season, FBS and FCS: pages, rosters, tables, crosswalks, then parsing | Commits and **pushes**, which publishes the season |
| `scripts/run_mfb_capture.sh` | Stages 01 and 02 in one browser session, for a one-off run. Add `--rosters` for stage 04 | No |
| `scripts/run_backfill_all.sh <newest> <oldest>` | Stages 01, 04, 02 and 05 for several seasons, newest first (`2026 2014`). It does not run 06, 07 or 03. Its default is `SHARDS=24`, above the shared limit today: pass `SHARDS=2` | Commits and **pushes** after each step, which starts the publish workflow. A push that fails is not reported: check `git status` at the end, and push what is left |

The single stages are `scripts/run_01_schedules.sh`, `run_02_games.sh`, `run_03_parse.sh`, `run_04_rosters.sh`,
`run_05_datasets.sh`, `run_06_xwalk.sh` and `run_07_player_xwalk.sh`. [RUNBOOK.md](../RUNBOOK.md) has the flags and
resume rules of each.

The daily run takes its pace from the environment, so it can change without a commit:

| Variable | Default | What it does |
|---|---|---|
| `MFB_MAX_CONTESTS` | 400 | Most new games to fetch in each division, so twice this in a run. With several workers it is split between them and rounded up |
| `MFB_WORKERS` | 1 | Processes, each with its own share of the work. Keep it at 4 or below |
| `MFB_ACADEMIC_YEAR` | the current one | Ending school year to capture |
| `MFB_DISCOVERY` | `scoreboard` | `full` reads every team page instead of recent scoreboard dates |
| `MFB_SCOREBOARD_LOOKBACK` | 3 | Days of scoreboards to read |
| `MFB_REFRESH_MAX_STALE_FRAC` | 0.5 | Share of team pages that may fail to refresh before the run fails |

One page takes about 16 seconds on one worker, so catching up a missed week can take hours.

Only the play-by-play page has to succeed. If another of a game's six pages fails, the game is still saved, with `null`
for that page, and later runs skip it. To try again, delete its file in
`mfb/raw/`, capture, and parse with `--force`.

## Divisions II and III

`--division 2` and `--division 3` need `--out <repository>/d23`, so those games never mix with Division I. Nothing
parses or publishes `d23/` yet.

## Known gaps

- Fall 2025: Furman at Campbell (`6419926`) and Bethune-Cookman at Grambling (`6400590`) have no play-by-play on the
  site. Their final scores are in the schedule.
- Overtime drives are missing from the play-by-play pages. The parser rebuilds them, one row per drive, from the drives
  page and the scoring summary, and marks them `ot_synthesized`.
- Some FCS pages name the defense in a drive's title, or number drives differently from page to page. The parser
  corrects both.

[DESIGN.md](DESIGN.md) has the first design of this capture. Where it gives a different pace or path, this page is
newer.
