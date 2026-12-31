# Universes and on-demand data

A universe is the set of tickers a strategy may trade. Stonks stores each universe as a named object and keeps its members point in time. A backtest on a date sees the names that were members on that date, including names that later died (principle P14).

Data follows the universe. You no longer ingest a fixed ticker list up front. When a lab run or an operator needs a universe over a window, Stonks fetches only the bars that are missing.

```mermaid
flowchart LR
  D[Universe definition] -->|refresh| M[universe_membership spans]
  M -->|members over a window| E[DataEnsurer]
  E -->|missing ranges only| S[DataSource]
  S --> L[(Lake bars)]
  M --> LAB[Lab run]
  M --> TICK[Production tick]
  L --> LAB
```

## Kinds of universe

| Kind | What it holds | Spec |
|---|---|---|
| `list` | Fixed tickers, or dated spans | `tickers`, `spans`, `start_date`. Also CSV import. |
| `exchange` | Every symbol a source lists on an exchange, delisted ones too | `exchange`, `source`, `security_types`, `include_delisted`, `start_date` |
| `rule` | A screen checked on the lake at each rebalance date | `start`, `end`, `rebalance`, `min_adv`, `min_price`, `asset_classes`, `security_types`, `sectors`, `exclude_sectors`, `exchanges`, and the screen keys `universe_id`, `filters`, `sort_by`, `descending`, `limit` (see [Screener](#screener)) |
| `index` | Index members rebuilt from a change history | `index_id`, `source`, `start_date` |

A plain `list` has survivorship bias unless its spans say when names joined and left. The lab preflight warns about it.

## Refresh

A refresh turns a definition into rows of `universe_membership` (migration 015). A ticker is a member from `start_date` up to the day before `end_date`. The refresh replaces the universe's rows each time, so running it twice changes nothing. An edit changes only the definition. The members stay as they were until the next refresh, and the console marks the universe as changed since.

- **exchange**: a span starts at the listing date, else the first bar, else `start_date`. A delisted name ends at its delisting date, else the day after its last bar. A delisted name with no dates and no bars stays a member up to the refresh date, with a warning. Ensure its data and refresh again to tighten it. The listings also fill the `instruments` table.
- **rule**: the filters run on each rebalance date (weekly, monthly or quarterly). A name joins on the date it passes and leaves on the date it fails. Rules read only the lake, so ensure the candidates' data first. Only real rebalance dates count: a refresh between two of them changes nothing. A rule with no `end` keeps the members it stored and only adds the rebalance dates after the last one it checked, so its past never changes. Changing the rule checks it again from `start`, and so does a refresh while it has matched nothing yet, so you can ensure the data later. A new name changes no members.
- **index**: the history is a snapshot of members plus dated additions and removals. Stonks walks back from the snapshot. Import a history as CSV or JSON, or name an adapter. For the S&P 500 use `eodhd`. `wikipedia_sp500` is only a fallback (see below).

  The `eodhd` adapter reads any index EODHD lists under `INDX` (about 1,700): today's members and every past member with its start and end dates, delisted names too. Index ids are canonical (`sp500` for `GSPC`, `nasdaq100` for `NDX`), else the vendor code in lower case (`ftse`). The backfill's `index_constituents` phase stores the same histories for every index, so `source = "stored"` reads them with no call. EODHD's history thins out going back: on 2026-10-12 the S&P 500 history named 476 members on 2020-06-01 and 304 on 2010-06-01. Some indices (NDX) have members but no history.

  The `wikipedia_sp500` adapter reads Wikipedia's "List of S&P 500 companies" page. In August 2026 Wikipedia removed the table of past changes from that page. The last revision with it is oldid 1368675864 (2026-08-10), so Wikipedia's history now ends there. Today's page lists only today's members, and a universe built from that alone is survivorship biased (P14). So the adapter now stops with an error when the page has no changes table, or no readable rows in it. Older revisions still parse.

  To use the old Wikipedia history, save an older revision, turn it into the CSV below, and import it. `--as-of` is the revision's date, the day its member list was true.

  ```bash
  curl -o sp500_2026-08-10.html "https://en.wikipedia.org/w/index.php?title=List_of_S%26P_500_companies&oldid=1368675864"
  uv run python -m stonks.universes.index_sources.wikipedia_sp500 sp500_2026-08-10.html --as-of 2026-08-10 --out sp500_history.csv
  uv run stonks universe import-index sp500 sp500_history.csv
  ```

  Then refresh a universe with `source = "stored"`. Names that changed after 2026-08-10 are missing, so prefer `eodhd` when you can.

  The `fja05680_sp500` adapter gives a free, survivorship-free S&P 500 history under its own index id, `sp500_pit`, so the `sp500` history from EODHD stays as it is. It reads the public [fja05680/sp500](https://github.com/fja05680/sp500) dataset by Farrell J. Aultman (MIT licence): one row per change day with the full member list from that day on, from 1996, kept by hand from Wikipedia and news. Delisted and renamed members keep the symbol they had then. The adapter keeps changes from 2010 on and turns the rest into the members on that day. Each import or refresh is only as current as the file's last row.

  ```bash
  curl -o components.csv "https://raw.githubusercontent.com/fja05680/sp500/master/S%26P%20500%20Historical%20Components%20%26%20Changes%20(Updated).csv"
  uv run python -m stonks.universes.index_sources.fja05680_sp500 components.csv --since 2010-01-01 --out sp500_pit.csv
  uv run stonks universe import-index sp500_pit sp500_pit.csv
  uv run stonks universe create sp500_pit --kind index --spec '{"index_id": "sp500_pit", "start_date": "2010-01-01"}'
  ```

  Or name the adapter in the spec (`"source": "fja05680_sp500"`) to fetch the file on every refresh.

  An index refresh whose history has members but no dated changes logs `universe.index.no_changes` and adds a warning to the result. It never passes quietly.

Imported files are data only: they are parsed, never run. A list CSV may be up to 10 MB and an index history up to 20 MB. A bad row fails with an error that names its line, for example `line 5: 'soon' is not a YYYY-MM-DD date`.

Every refresh and every index import writes one audit row (`universe.refreshed`, `universe.index_imported`). It names who did it and lists the members added and removed (up to 200 names each, with the full counts).

CSV for an index history:

```text
date,ticker,action
2024-01-02,AAPL.US,member
2023-06-01,NEWCO.US,add
2023-06-01,OLDCO.US,remove
```

### When a refresh fails

The members change in one transaction, at the very end. A refresh that fails, is cancelled while it waits, or is cut off by a crash leaves the members of the last good refresh as they were. The universe's page then shows when it failed and why in plain words, next to the time of the last good refresh, and the list marks it "Last refresh failed". The next good refresh clears it.

### Out of date

A universe is out of date (`stale` on the API) when two NYSE session closes have passed since its last refresh, or when its last refresh did not finish. The daily `universes_refresh` job runs after every close, so this means it missed a run. A universe that never refreshed is not out of date: it has no members yet. The list and the page say so, and the tick that trades it logs `tick.universe_stale`, adds `stale_universe` to its summary and tells the admins once a day. It still trades the members of the last good refresh.

### Members per year

The universe's page downloads two CSV files: the members on the picked date (`GET /api/exports/universe-members`) and every membership span (`GET /api/exports/universe-history`). A cell that starts with `=`, `+`, `-` or `@` gets a `'` in front, so a spreadsheet never runs it. The span file has the columns `joined` and `left`. `left` is the first day the name is no longer a member. The members file feeds the CSV import of a list.

`GET /api/universes/{id}/coverage` (MCP `get_universe_coverage`, CLI `stonks universe coverage`, the page's Members per year section) counts the members on 30 June of each past year since the first dated change, and today, against the count today. A year under 90 percent of today is thin, and a warning says so: a history that names fewer members going back favours the names that survived (P14). For example, EODHD named 476 S&P 500 members on 2020-06-01 and 304 on 2010-06-01.

### Dates

Members are read for a calendar day. Without `as_of`, the API and the CLI use today's date in UTC and say so (`as_of_default`, "(today in UTC)"). The page asks for the person's own date instead and names their time zone. Refresh times show in the person's time zone, named under the time.

### Member keys

An index history names each member by the symbol it had then. The lake keeps bars under the vendor's key of today. So a list or index refresh maps every member to the stored key that holds its history over its member window (`universes/member_keys.py`):

- **Case.** EODHD's index history writes delisted names in upper case (`CSRA_OLD.US`). The backfill stores `CSRA_old.US`. The member takes the stored spelling.
- **Renames.** A renamed company's history sits under its new symbol. Two sources list the changes, and the resolver reads both:
  - the curated seed in `universes/symbol_changes.py`, written by hand (`RE.US` to `EG.US`, `FB.US` to `META.US`, `HCN.US` to `WELL.US`, `UA-C.US` to `UA.US`, ...);
  - the lake table `symbol_changes` (migration 028), for vendor rows and rows an admin adds. A row runs from `valid_from` (empty: always) to `valid_to`.

  Admins keep the stored rows under **Universes, Symbol changes** in the console (`/api/symbol-changes`). Adding or removing a row takes a reason and writes an audit row (`symbol_change.added`, `symbol_change.removed`) with the admin's name. The list shows who added each row and why. The curated seed is shown read only: change it in code.

  The part of a member window inside a change reads the new key. A chain follows the new key's later changes only (`HCP` to `PEAK` to `DOC`), never one on the same day, which concerns another company (Under Armour's class A left `UA` the day class C took it). Add a row when a refresh warns about a renamed member.
- **Reused symbols.** When a symbol is reused, the vendor moves the old company's history to `<symbol>_old`. Of the stored series of a symbol, the one whose bars cover the member window wins.

When no stored series covers a member window, the refresh keeps the key and adds a warning that names the series it found. Two spans the index lists under one key stay apart, so each is judged on its own (old Fox until 2019, new Fox after).

### Permanent instrument ids

A ticker is a name, and names move. The lake table `instrument_ids` (migration 031) gives the instrument behind each stored key an id (`ins_...`) that never changes. Every table that has a ticker joins to it on that ticker, so bars, membership and profiles join with one line of SQL:

```sql
SELECT m.universe_id, n.instrument_id, m.start_date, m.end_date
  FROM universe_membership m JOIN instrument_ids n USING (ticker);
```

- **A ticker change.** When a symbol change takes effect, the id moves to the new key and the old key gets a new id for its next owner. This runs when a change is stored and on every universe refresh. A key the lake first saw after the change already names today's company, so nothing moves.
- **A reused ticker.** When the vendor moves the old company to `<symbol>_old`, the id follows it if the ISINs prove the move: the `_old` key carries the ISIN the plain key had, and the plain key now carries another. Without an ISIN, add a symbol change to the `_old` key.
- **An ISIN change alone** keeps the id. A reverse split or a new domicile changes the ISIN of the same company.

`instrument_id_changes` keeps every move. An id that turned out to be a second id of the same company still finds it. `InstrumentIndex` (`universes/instruments.py`) reads by id: `ids_at` gives the id a ticker named on a past day, `bars`, `membership` and `fund_holdings` return rows with their `instrument_id`. Fund holdings use the ticker of the day of the list, so a 2021 list that says `FB.US` joins Meta.

The symbol changes above stay the one source of renames. The id is added next to the ticker, which stays the key of every table.

### Reused tickers

A key can still hold a later company's bars: the index names the old member by a symbol that a later company took, and no change or `_old` series maps it. The sign is the series' first bar. When it comes more than 31 days after both the span start and the lake's horizon (the earliest first bar of the universe), the span is a reused ticker (`universes/member_series.py`). The horizon guard keeps a lake that holds only recent years from flagging every member. A series that starts where the lake first asked the vendor for it (the data ensurer fetches only a run's window) is cut by that fetch, so it is never flagged.

The lab finds these spans once per run, the preflight lists them as `reused_ticker`, and every backtest drops them from the membership, so those bars never trade as the member. A backtest outside the lab finds them itself. Refresh a universe again after a backfill so the keys pick up new series. The data ensurer also reads and writes a ticker under its stored spelling, so a case variant never fails.

## Owners and sharing

A universe you create is yours and private: only you and admins see it. One switch on its page, Shared with everyone, lets every signed-in person read it (members, history, use in a screen); only you and admins can still change, refresh, fill, share or delete it. The universe the daily trading run trades (`[production].universe`) is readable by everyone whatever its switch. So is one that an active strategy or a switched-on subscription uses, for as long as it does. A universe with no owner (stored before owners existed) is readable by everyone and belongs to the admins: only an admin can change, share or delete it, and the first admin to flip its switch becomes its owner. A universe made with `stonks universe create` in the shell is owned by the shell's admin and shared with everyone. While the app runs the same command goes through it, and the universe starts private like any other. The page says who made the universe and who changed it last, and the audit log keeps every change.

Every change to a definition (create, edit, index import, delete, refresh started, share) writes a row to the audit log with who, when, and the old and new definition. Only a change to the universe the daily trading run trades needs a reason, and only admins make it.

A universe you cannot see answers like one that does not exist, everywhere: lab runs, sweeps, factor values and tear sheets, screens, the chat's picker and the trial ledger. A rule universe or a screen alert that starts from someone else's universe stops working when that universe turns private again, and says so.

**A universe in use is never deleted.** The delete is refused (409 `universe_in_use`) and lists everything that names it: the daily trading run, the market breadth card, each registered strategy whose lab run was on it (retired ones too, so the result can be checked again), each rule universe that starts from it and each screen alert. Another person's screen alert is counted but not named. Point them at another universe first. `stonks universe delete` keeps the same guard.

Names, descriptions and files come from people, so they are plain text: a name is one line of at most 200 characters, a description 2,000, and control and hidden characters are taken out. A ticker in a list or an index file is refused when it holds spaces or markup.

## On-demand data

`DataEnsurer` (`ingest/ensure.py`) takes tickers, a window and an interval.

1. It clips the window to today and to the plan's limit. The EODHD free tier keeps one year of daily prices and has no intraday or bulk data, so the start moves and the report warns.
2. It subtracts what the lake already has and the ranges it already asked for (`bar_fetch_ranges`). A dead name with no data is not asked for again.
3. It drops gaps that hold no closed session: weekends, market holidays, and today before the close. The market calendar decides. A ticker with no known calendar counts every weekday.
4. It fetches the gaps on a thread pool, with one rate limiter per source.
5. On a paid plan, an exchange that misses the same few days is fetched with one bulk call a day. If that fails it falls back to one call per ticker. A name that misses more days than a bulk run covers, such as a dead name, is fetched on its own and the rest still use bulk.
6. One thread writes everything through the ingest pipeline, with quality checks and one `ingest_runs` row. A failing ticker is logged and skipped. When the pipeline has a fallback source, it asks the fallback only for that ticker's own gaps, plus the overlap below.
7. The bars of a ticker leave memory once they are stored. Only the number of bars per day is kept, for `bar_fetch_ranges`.

A universe ensure job where every ticker failed ends as `failed` with a plain sentence, and keeps its counts. When some tickers were fetched or were up to date, it ends as `succeeded` and the report counts the failed ones. `stonks universe ensure` exits 1 in the first case.

### Holes in intraday bars

An intraday update that fails part way keeps what it stored. When newer bars were already there, a hole stays between the two. The ensurer looks for stretches of more than 7 days without a bar between the first and the last stored one. It asks for one range from the first to the last such stretch, and logs it, so a thinly traded name is asked about once. Shorter holes, and holes inside daily bars, are not looked for.

### Adjusted prices stay on one basis

Vendors send `adj_close` adjusted as of the day you fetch. Bars fetched on different days can sit on different bases, and a split then looks like a crash (P13). So:

- Each daily fetch starts 5 stored bars before the gap (`overlap_bars`). In bulk mode the last stored day is fetched too.
- If the vendor's `adj_close / close` on an overlapping bar differs from the stored one by more than `adjustment_tolerance` (0.05%), a split or dividend happened since the last fetch. The ticker's whole history is fetched again in the same run. The report lists it under `readjusted`.
- Bars older than the vendor's history limit (one year on the EODHD free tier) cannot be fetched again. Their `adj_close` is multiplied by the same factor.
- Every daily writer runs the same check, not only the ensurer. When `stonks ingest prices` or the scheduled ingest refetches the last few days and their basis moved, the stored bars older than the batch get their `adj_close` multiplied by the factor. The run's quality summary lists the ticker under `readjusted`.
- A fallback source is asked for the overlap too, so its rows get the same check.

### Unfinished daily bars are never stored

A vendor's bar for today holds the latest trade until the session closes. The ingest pipeline drops any daily bar whose session has not closed yet, for every ingest, not only the ensurer. The ensurer does not record that day as fetched, so it asks again after the close. A partial bar stored before this rule existed is overwritten by the overlap of the next fetch.

Intraday bars follow the same idea. The ensurer stores only bars that are complete (bar start plus its length is past now). A day counts as covered only when its last stored bar reaches the session close, and a session still open is never recorded as fetched. So an ensure run in the middle of a session fetches the rest of that day next time.

## Settings

`[ensure]` in `config/default.toml` sets how fetches run.

| Key | Default | Meaning |
|---|---|---|
| `max_workers` | 8 | Fetches at once |
| `requests_per_second` | `eodhd = 10`, `yahoo = 2` | Rate limit per source |
| `default_requests_per_second` | 5 | Rate limit for other sources |
| `plans` | `eodhd = "free"` | Data plan per source. It sets the history, intraday and bulk limits. |
| `bulk` | false | One bulk call per exchange and day, on plans that allow it |
| `bulk_max_days`, `bulk_min_tickers` | 5, 20 | When bulk is worth it |
| `prefetch_window` | 64 | Tickers fetched ahead of the writer |
| `prefetch_bars` | 500000 | About how many bars are fetched ahead of the writer. It bounds memory: a bar takes over 1 KB. One ticker is always fetched ahead. |
| `settle_days` | 14 | Empty answers this recent are asked again |

`[production].universe` is a ticker list or a universe id:

```toml
[production]
universe = "sp500"          # members on the tick's date
# universe = ["AAPL.US", "MSFT.US"]   # a fixed list works as before
```

## Commands

```bash
uv run stonks universe list
uv run stonks universe create mine --tickers AAPL.US,MSFT.US
uv run stonks universe create mine --csv mine.csv
uv run stonks universe create us_all --kind exchange --spec '{"exchange": "US"}'
uv run stonks universe refresh mine [--as-of 2026-01-02]
uv run stonks universe show mine
uv run stonks universe members mine --as-of 2026-01-02
uv run stonks universe listed NYSE --as-of 2015-06-01   # what was listed that day
uv run stonks universe update mine --tickers AAPL.US,MSFT.US,NVDA.US [--name ... --spec JSON]
uv run stonks universe history mine [--ticker AAPL]
uv run stonks universe coverage mine   # members per year against today
uv run stonks universe ensure mine --start 2025-01-01 --end 2025-12-31 [--interval 1d --source eodhd]
uv run stonks universe import-index sp500 history.csv
uv run stonks universe delete-index-day sp500 2026-02-02 --reason "a wrong file"   # admins: remove one day of an index history
uv run stonks universe delete mine --yes [--reason WHY]   # create, update and import-index take --reason too; a universe that trading uses needs one
uv run stonks lab run momentum --universe-id mine --ensure-data --start 2025-01-01 --end 2025-12-31
```

These commands open the lake. While `stonks serve` runs, use the API or the console.

## Where it is used

- **Lab**: `stonks lab run --universe-id` takes every member over the window. `--ensure-data` fetches the missing bars first (window plus the strategy's warm-up). Over the API, a lab run takes `universe_id` and `ensure_data`. The fetch runs as its own `lab_ensure` job on the lake writer lane before the lab job, and the result names it in `ensure_job_id`.
- **Tick**: with a universe id in `[production].universe`, the tick trades the members on its date. Explicit tickers (`--tickers`, the request's `tickers`) still win. A universe with no members stops the tick with a clear error.
- **Sweeps**: `POST /api/lab/sweeps` takes `universe` or `universe_id`.
- **Scheduler**: the default `universes_refresh` job runs 20 minutes after the NYSE close, before the ingest and the tick. It refreshes every stored universe, then fetches missing bars over the last `ensure_days` (default 10). It skips when no universe is stored. Params: `ensure_days`, `interval`, `source`, `ensure = false` to only refresh.
- **API**: `/api/universes` lists, shows, creates, edits (`PUT /{id}`) and deletes. `/members?as_of=` gives members on a day. `/history` gives the membership spans, latest change first, and `?ticker=` narrows them. `/coverage` gives the members per year against today. `/exchanges` lists the exchanges our instruments name, for an exchange universe. `POST /{id}/refresh` and `POST /{id}/ensure` run as background jobs, because DuckDB has one writer. `POST /index-history` imports a history. Creating, editing, refreshing and importing need `lab.run`, deleting needs `universe.admin` (admins). The universe the tick trades is an admin setting, so creating it while it is missing, editing it, or importing the index it follows needs `universe.admin` too. An index import never holds a date after today. An index other people rely on (one an index source offers, such as `sp500`, one someone else imported first, or one another person's universe follows) needs `universe.admin` to import; import your own list under a new index id. `DELETE /index-history/{index_id}/{day}?reason=` (admins) removes the snapshot and the changes of one day.
- **What was listed on a day**: `GET /api/market/listings?as_of=&exchange=` (MCP `list_listings`, CLI `stonks universe listed`) reads the instruments listed on a past day straight from the lake, with no stored universe. Names delisted since are included. It uses the dates of the `exchange` kind above. `listed_from` is null when no listing date and no daily bar is stored, and such a name counts as listed. `exchange` is a venue (`NYSE`) or the code at the end of the ticker (`US`).
- **MCP**: `list_universes`, `get_universe`, `get_universe_members`, `get_universe_history`, `get_universe_coverage`, `list_universe_exchanges`, and the guarded `create_universe`, `update_universe`, `refresh_universe`, `ensure_universe_data`, `import_index_history` and `delete_universe`, which need `confirm=true`.
- **Console**: the Universes page (`/universes`, in the System menu for admins, and linked from Data, the screener and the lab forms) lists, creates and edits each kind, shows members on a date and the membership history, runs Refresh and Fetch missing data as jobs, and deletes with the id typed. A rule is built with the screener's filter builder. See `docs/ui.md`. `wait_for_job` returns the typed refresh and ensure results.

## Screener

A screen filters instruments on price, fundamental and calendar metrics, on the lake as it was on a date. It is built on the `rule` universe, so a screen you like becomes a universe for the lab.

```mermaid
flowchart LR
  R[Rule filters: listed, class, sector, exchange, price, volume] --> C[Candidates]
  U[Optional stored universe] --> C
  C --> M[Metrics on the date]
  M --> F[Metric filters, sort, top N]
  F --> O[Rows]
  F -->|save as universe| RU[rule universe: the screen at each rebalance]
```

A spec has the rule filters (`asset_classes`, `security_types`, `sectors`, `exclude_sectors`, `exchanges`, `min_price`, `min_adv`), an optional `universe_id` to start from its members, `filters` such as `{"metric": "pe_ratio", "min": 0, "max": 15}`, then `sort_by`, `descending`, `limit` and extra `columns` to show.

Funds and ETFs are equities, because the asset classes are a closed set (`equity`, `crypto`, `commodity`, `bond`) with no fund class. EODHD lists about 95,000 funds under `.EUFUND` alone. So `asset_classes: ["equity"]` keeps them. Add `security_types: ["common_stock", "adr"]` to keep only stocks, or `["etf", "fund"]` to keep only funds. `security_types` filters equities only: other asset classes pass it, and an equity whose kind is not known yet counts as common stock. In the console, Stocks and ETFs and funds are two separate choices.

```json
{
  "universe_id": "sp500",
  "filters": [
    {"metric": "pe_ratio", "max": 15},
    {"metric": "return_12m", "min": 0}
  ],
  "sort_by": "dividend_yield",
  "limit": 20
}
```

### Metrics

| Group | Metrics |
|---|---|
| price | `price`, `dollar_volume_20d`, `traded_value_median_20d`, `return_1m`, `return_3m`, `return_6m`, `return_12m`, `volatility_3m`, `from_high_52w` |
| technical | `rsi_14` (Wilder's RSI over 14 sessions), `from_sma_20`, `from_sma_50`, `from_sma_200` (last close against the simple average), `relative_volume` (last session's volume over the 20 before), `atr_pct` (mean true range of 14 sessions over the close), `beta` (against `beta_benchmark`, `SPY.US` by default, up to a year of daily returns) |
| fundamental | `market_cap`, `pe_ratio`, `pb_ratio`, `ps_ratio`, `dividend_yield`, `net_margin`, `roe`, `debt_to_equity`, `revenue_growth` |
| calendar | `days_to_earnings`, `days_to_ex_dividend`: calendar days to the next event, 0 on the day itself. A maximum of 7 keeps names that report within a week |

`traded_value_median_20d` is the median day of close times volume over the last 20 sessions, so one block trade cannot make a thin name look liquid. With `base_currency` set, every money metric compares in that currency at the rate known on the date. A rule universe with `"base_currency": "EUR"` and filters on `price`, `market_cap` and `traded_value_median_20d` keeps only the names above those floors in euro on each rebalance date, before any ranking reads it.

`GET /api/screener/metrics` lists them with units. A new metric is one `ScreenMetric` class in `screener/metrics/`. Any factor of the factor library is a metric too, as `factor:<id>` (`factor:ROC20`), valued as the factor is at the close of the screen date. So is a ranking of yours, as `factor:rks_1a2b3c`: the saved screen keeps the version it was saved with ([factors](factors.md#use-a-ranking-by-its-id)).

The sector filter uses the sector Stonks knew on the screen date (`instrument_sector_versions`), not today's label. With a base currency, `min_price` and `min_adv` compare in it too, at the FX rate known on the date.

Every value is point in time (P12). Returns use adjusted closes up to the date. A last bar more than 10 days old means no price. Flows (revenue, net income) sum the last four quarters filed before the date, else the last annual statement. A statement counts from the day after its filing date, and one with no filing date counts as known 90 days after its period end. Each period uses the version Stonks knew on the date, so a later restatement never leaks back. The balance sheet is the latest one filed. For a US company, the figures it filed with the SEC come first and the vendor's fill the rest, as for [factors](factors.md#where-a-value-comes-from). A balance only the SEC has gives no debt to equity, because the SEC data here has no short term debt. The market cap is the stored one near the date, else price times shares.

The calendar metrics read the dates Stonks had seen by the end of the screen date, without the ones the source had stopped listing by then. A screen on a day before Stonks first stored the calendars has no values for them.

A ticker with no value for a metric fails that metric's filter and sorts last. A loss has no P/E. Negative equity has no P/B or ROE. P/E, P/B and P/S compare like with like: the statement figures are converted from their reporting currency to the quote currency at the FX rate known on the screen date, so a London name quoted in pence that reports in dollars gets a true ratio. With no rate the ratio is left out and the ticker is named in `fx_missing`.

### Large screens

A screen over a whole exchange can have thousands of candidates. Three things keep it fast and safe.

```mermaid
flowchart LR
  S[POST /size] -->|over the cap| X[Stop: narrow the screen]
  S -->|above the job threshold| J[POST /jobs: background job with progress]
  S -->|small| R[POST /run]
  R -->|slower than request_seconds| J
  J --> Res[GET /jobs/ID/result]
  R --> C[(Result cache: spec and date)]
  J --> C
```

- **A candidate cap.** When the rule keeps more than `max_candidates` names, the screen stops before it reads any metric. The API answers 422 with the count, the cap and how to narrow it: a universe, asset classes, sectors, exchanges, `min_price` or `min_adv`.
- **A background job.** `POST /api/screener/size` counts the candidates and says `use_job` above `job_threshold`. `POST /api/screener/jobs` queues the `screen_run` job. Follow it at `/api/jobs/{id}` or its event stream, with one progress step per metric, and cancel it there. Read the rows at `GET /api/screener/jobs/{id}/result`. The console does this by itself above the threshold.
- **A time limit in a request.** A screen that is still running after `request_seconds` is stopped and answered with 409 `needs_job`. The console and the MCP tool then start the job. The job has no such limit, and cancelling it stops the query that is running.
- **A short cache.** The same spec on the same date returns the stored result for `cache_seconds`, marked `cached: true`. A write of bars, statements, market caps, dividends, splits, calendar events, sectors or FX rates drops it at once.

A result says how fresh its data is: `last_bar_date`, `last_statement_date`, and `stale` (`bars` before `last_session`, the last closed session, or `statements` more than 200 days before the screen date) with the same in plain `warnings`. `filter_drops` counts what each filter removes on its own, so an empty screen can say which one to loosen. `metric_ranges` gives the lowest and highest value of each filter's metric among the candidates, before the filters. `POST /api/screener/ranges` gives the same for any metrics without a run, and the console shows it next to each filter. A screen that fails on the lake answers `screen_failed` with a plain sentence, and the raw error for admins only. The console downloads the matches as CSV (formula cells escaped) and adds picked or all matches to a watchlist (`POST /api/watchlists/{id}/tickers`).

Metrics come from a few set-based DuckDB queries over all candidates at once, never a loop per ticker. The point-in-time rules above do not change, and a test checks the batched values against the old per-ticker ones and against data that arrives after the date.

On a synthetic lake of 5,000 tickers with 300 days of bars, the price and fundamental metrics took 5.3 seconds before and 0.6 seconds after. The seven chart setup metrics (`setup_*`) are not batched: each one reads the bars into pandas and adjusts them ticker by ticker through the factor engine, so every metric together takes about 36 seconds on a CI runner. The `screener` case of `tools/benchmark_gate.py` times every metric and fails CI past 1.5 times that, and warns past 2 seconds. Rerun it with `uv run python -m tools.screener_bench`.

```toml
[screener]
max_candidates = 10000
job_threshold = 1000
cache_seconds = 300   # 0 turns the cache off
cache_entries = 32
request_seconds = 2     # slower screens run as a job
max_alerts = 20         # screen alerts per person
alert_seconds = 30      # one alert's screen is cut off after this
alert_run_seconds = 120 # the whole alert run
```

### Preset screens

The Screener offers a few named screens to start from: Value, Momentum, Quality, New 52-week highs and Dividend income (`src/stonks/screener/presets.py`). Each keeps to stocks (no funds or ETFs) that trade at least 1 million a day. Opening one fills the form as a new screen named after it. Run it as it is, change it, or save it as your own. Someone with no saved screen sees them first, with a line on what each looks for. Once screens are saved, the presets sit in a quieter row under them (REQ-UNIV-SCR-21).

| Preset | Keeps | Sorted by |
|---|---|---|
| Value | P/E 0 to 15, P/B 0 to 3 | P/E, lowest first |
| Momentum | 6-month return at least 10%, within 10% of the 52-week high, price at least 5 | 6-month return |
| Quality | return on equity at least 15%, net margin at least 10%, debt to equity at most 1 | return on equity |
| New 52-week highs | within 1% of the highest close of the past year | 3-month return |
| Dividend income | dividend yield 3% to 12%, a positive P/E | dividend yield |

A new preset is one more entry in `presets.py`, and a line of console words with its Greek in `web/src/app/pages/screener/screen-presets.ts`.

### Saved screens and universes

Saved screens belong to one person, like watchlists. Another person's screen is a 404. A person keeps at most 100.

Save a screen as a universe in one of two modes:

- **rule** (default): a `rule` universe that runs the screen at each rebalance date from `start` (default a year ago). The lab sees who passed on each day, dead names too (P14).
- **snapshot**: today's matches as a fixed `list`. It carries survivorship bias, and the result warns about it.

Both queue the universe refresh, so members appear when the job ends. The saved universe links to its page on the Universes page, where you can edit it later.

### Commands, API and MCP

```bash
uv run stonks screener metrics
uv run stonks screener presets [--json]
uv run stonks screener run --spec '{"sectors": ["Technology"], "sort_by": "return_12m", "limit": 20}' [--as-of YYYY-MM-DD]
uv run stonks screener save NAME --spec JSON | list | delete ID
uv run stonks screener run --screen ID
uv run stonks screener universe ID (--spec JSON | --screen ID) [--mode rule|snapshot] [--start ... --end ...] [--rebalance monthly]
```

- API: `GET /api/screener/metrics`, `GET /api/screener/presets`, `POST /api/screener/run`, `POST /api/screener/size`, `POST /api/screener/ranges`, `POST /api/screener/jobs` with `GET /api/screener/jobs/{id}/result`, `/api/screener/screens` (list, create, get, update, delete) and `POST /api/screener/universes`.
- MCP: `list_screen_metrics`, `list_screen_presets`, `run_screen`, `list_screens`, `get_screen`, `create_screen`, `update_screen`, and the guarded `save_screen_as_universe` and `delete_screen`, which need `confirm=true`.

Running a screen, as a job too, needs `data.read`. Saving one needs `portfolio.manage`. Saving it as a universe needs `lab.run`.

### Screen alerts

A saved screen can run daily or weekly after the price update and notify you about names that newly match (roadmap 23.17), and about names that drop out when you turn that on for the alert. The first run only notes the matches. See [operations](operations.md#screen-alerts).

An alert is a research match, not a signal, and the message says so. It never places or drafts an order. A test fails if the code of screens, universes, factors or calendars imports the code that trades. A person holds at most 20 alerts.

- API: `GET /api/screener/alerts`, `GET /api/screener/alerts/events`, `GET|PUT|DELETE /api/screener/screens/{id}/alert`, and `POST /api/screener/alerts/evaluate` for the operator. It queues the `screen_alerts_run` job, and `GET /api/screener/alerts/runs/{id}/result` has its counts.
- MCP: `list_screen_alerts`, `list_screen_alert_events`, `set_screen_alert` and the guarded `delete_screen_alert`.
- Changing an alert needs `notifications.manage`.


### Money in one currency

Price, dollar volume and market cap compare in one base currency, so a London name in pence and a US name in dollars sort together. The default is your first portfolio's currency; a screen can name another with `base_currency`. Values convert at the FX rate known on the screen date (`stonks ingest fx`), pence and other minor units scale to the major unit first, and a ticker with no rate is left out of the money metric and named in `fx_missing`. The rule's `min_price` and `min_adv` still compare in each instrument's own currency.

## Size limits

There is no limit per person on universes or jobs. Only sizes are capped, and a refusal is a 409 that names the cap:

| What | Cap |
|---|---|
| Saved screens | 100 per person |
| Screen alerts | 20 per person (`[screener] max_alerts`) |
| A ticker list as CSV | 10 MB |
| An index history import | 20 MB |

## Reading an index

`GET /api/market/indices/{id}/members` reads the stored history and never calls a vendor. An index that is not stored answers 409 `needs_job`. `POST /api/market/indices/{id}/fetch` (needs `lab.run`) queues the `index_fetch` job, which draws from the one daily vendor budget and keeps the reserve for the daily run and the backfill. The console's **Add from** picker does both steps. The MCP tool is `fetch_index` with `confirm=true`.

## Adding a kind or an index source

A new kind is one module in `universes/providers/` with a `UniverseProvider` subclass. A new index adapter is one module in `universes/index_sources/` with an `IndexSource` subclass. Both registries find them. Vendor parsing stays in the adapter.
