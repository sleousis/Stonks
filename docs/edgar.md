# EDGAR filings

SEC EDGAR is the primary source for US company filings. It is free and needs no key. Stonks reads these from it, all point in time:

| What | Lake table | Used by |
|------|------------|---------|
| Filings: form, acceptance time, 8-K item codes | `corporate_filings` | the calendar, the `filing_events` strategy and the event study |
| Form 4 insider trades, one row per line of the report | `insider_transactions` (with `known_at`) | the `insider_net_buying` factor, the swing strategies |
| 13F holdings of institutional managers | `institutional_holdings` | your own research |
| Statement figures as filed, each correction a new version | `filed_fact_versions` | point-in-time statement research, the load check |
| The text of a filing, read when somebody asks | not stored | the assistant and MCP clients, to quote it |

```mermaid
flowchart LR
  E[SEC EDGAR] -->|stonks ingest edgar| L[(Lake)]
  L --> C[Calendar: current reports]
  L --> S[filing_events strategy]
  S --> V[Event study]
  L --> F[insider_net_buying factor]
```

## Set it up

The SEC asks every client to name itself with a contact address. Set a User-Agent with your name and email. It is not a secret.

```toml
[sources.edgar]
user_agent = "Jane Trader jane@example.com"
```

Or set `STONKS_EDGAR_USER_AGENT`. Without it, `stonks ingest edgar` refuses to start.

## Pull filings

```bash
uv run stonks ingest edgar --tickers AAPL.US,MSFT.US --since 2024-01-01
uv run stonks ingest edgar --kinds holdings --filers 1067983 --since 2025-01-01
```

- `--kinds` takes `filings`, `insiders`, `holdings` and `facts` (default `filings,insiders`).
- Filings keep the forms in `[sources.edgar] forms` (8-K, 10-Q and 10-K by default).
- Holdings name managers by CIK. A holding gets a ticker when the lake knows its CUSIP.
- Each ticker or filer is one unit of the `ingest_runs` row. A document EDGAR does not have is skipped with a warning and the rest of the ticker still lands. When EDGAR refuses or fails half way through, the whole ticker is tried again, so no report goes missing without a word.

## Statement figures as filed

`--kinds facts` reads the SEC's company facts: every figure a company tagged in its filings, once for each filing that reported it.

```bash
uv run stonks ingest edgar --kinds facts --tickers AAPL.US,MSFT.US
```

- The first value of a figure is stored as first filed, with the accession number of its filing.
- A later filing with another value for the same figure is a correction. It is stored as a new version with its own filing. A filing that repeats the value adds nothing.
- Each version counts from its filing's acceptance time. When that time is unknown, it counts from the day after the filing date.
- A decision reads only the versions known by then, so a correction never reaches an earlier decision.
- Only the line items in `LINE_ITEMS` (`src/stonks/ingest/sources/sec_facts.py`) are kept: revenue, net income, total assets, equity, operating cash flow and about 30 more. A company that uses an element not in the map has no figure for it. Add the element there.

```python
from stonks.store.filed_facts import as_filed_values
from stonks.store.pit import PointInTimeLake

view = PointInTimeLake(lake, "2026-06-01")
latest = as_filed_values(view.get_filed_facts(["AAPL.US"], line_items=["net_income"]))
```

`version` is 1 for the value as first filed, 2 for the first correction, and so on.

### Quarters the filings do not print

A quarterly report prints cash flows from the start of the year, and nobody files a report for the fourth quarter. Stonks works both out from what is filed (`src/stonks/store/filed_quarters.py`): nine months less six is the third quarter, the year less nine months is the fourth. Every decision, screen and factor reads them like a printed figure.

- Both inputs are the same element, in the same currency, from the same start. Figures per share are never subtracted.
- The quarter counts from the day the last of its two inputs was known, and names that filing.
- A quarter the company printed itself wins.
- When only one of the two inputs was corrected, the quarter is empty until the other is corrected too. This also holds for a second correction of one input. The two would not stand on the same basis.

Nothing new is stored. The quarters are worked out when they are read.

### The last twelve months and ratios

`GET /api/market/instruments/{ticker}/filed-accounts` gives a US company's quarters, years, last twelve months and basic ratios from its SEC filings alone. The assistant and MCP clients read it with `get_filed_accounts`.

- Every figure lists the accession numbers of its filings. `worked_out` marks a figure Stonks worked out from others.
- All amounts are in one currency, the one the company files most of its recent figures in.
- The last twelve months are the year, when it just ended, or four quarters in a row of one element. Otherwise the line is left out.
- The ratios are gross, operating, net and free cash flow margin, return on equity and on assets, current ratio, liabilities to assets, and long-term debt to equity. A ratio is left out when a figure is missing or the figure to divide by is zero or less.
- With `as_of` the answer holds only what was filed by that day.

### Check the load

The SEC publishes every quarter's filings as [financial statement data sets](https://www.sec.gov/dera/data/financial-statement-data-sets). Download one zip and compare:

```bash
uv run stonks audit filed-facts --data-set 2026q3.zip --misses-csv misses.csv
```

It reads the lake only, so point `--lake` at a backup copy while the app runs. For each stored figure whose filing is in the data set, it looks for the same element, unit, period end and length. A figure matches within 0.5%. The command exits 1 below 99% and lists the misses.

### Review against the filings

The load check compares stored figures with data sets built from the same filings, so it proves the loading and not the data. The filing review asks a person (REQ-LEAD-HIST-16):

```bash
uv run stonks audit filing-review draw --out review.csv [--filings 30 --corrected 10 --figures 5 --seed 7]
uv run stonks audit filing-review score review.csv [--required 150 --allowed-misses 2 --json review.json]
```

`draw` picks filings at random, 10 of them later corrected, with five figures each as that filing reported them and a link to the filing on EDGAR. A person opens each filing and types the figure they read into `document_value`. `score` tallies the sheet: at least 148 of 150 figures must match within 0.5%, and it exits 1 while the review fails or is not finished. It also reports what share of the first filed values the data vendor's statements now report otherwise (more than 0.1% apart). That share is what storing figures as filed adds over a source that fills values back. If it is small, it says so. The share is taken on the fixed 200 companies of the load check, or on `--tickers`.

The console has the same review for admins under **Data, Filing review**. It draws the filings, hides each stored figure until a person has typed what the filing says, keeps every reading and shows the score and the vendor's share on one page.

### Sample check against a second source

```bash
uv run stonks audit sample-check [--prices 300 --statements 300 --seed 7 --json check.json]
```

It draws a random sample of stored history and compares it with a second source:

- **Prices**: daily bars, split days and dividend ex-days. For each point it compares the one-day adjusted return into that day with the second price source (`[production.price_check] source`, Yahoo by default, or `--source`). Returns, not levels, so sources that adjust from different bases still agree, while a missed split or dividend shows up. 99% must match within 0.5 points.
- **Statements**: stored statement values against the SEC figure for the same company, line item, period end (within a week) and period length, the latest version of each. 97% must match within 0.5%. A value only signed the other way matches, as sources sign costs differently.

A point or value the second source cannot check is counted apart and never judged. It reads the lake only and exits 1 when a half is under its rate.

The `sample_check` scheduler job runs the same check once a month (REQ-LEAD-HIST-13). It fires each Sunday and runs when the last run is `every_days` old. Every run is a `sample_checks` row with both match rates, and a half under its gate alerts the admins. `GET /api/health/sample-check` reads the newest run and `POST /api/health/sample-check/run` (admins, `force` to run now) starts one. It is off by default because it asks the second source over the network:

```toml
[production.sample_check]
enabled = true
source = "yahoo"           # default: [production.price_check] source
every_days = 28
prices = 300
statements = 300
min_price_rate = 0.99
min_statement_rate = 0.97
```

## Quote a filing

`GET /api/market/instruments/{ticker}/filing-text` gives passages of a filing to quote. The assistant and MCP clients read them with `get_filing_text`.

- It takes the newest filing of a `form` (`10-K` by default) or one `accession_number`. With `as_of` it finds only what was filed by that day.
- `section` names an item: `1A` for risk factors, `7` for the management's discussion, `2.02` for earnings in an 8-K. A 10-Q uses some numbers twice, so name the part as well: `Part II, Item 1A`. Without a section the answer lists the sections of the filing.
- `find` keeps the passages that hold these words.
- Each passage has its part, item, nearest heading, its number in the section, and a link that opens the filing at that place in most browsers.

The filing must be in the stored list (`--kinds filings`). Its document is read from the SEC on the first question and the last four stay in memory. Nothing is stored. When the SEC does not answer, the question fails with a plain sentence and can be asked again.

The text is written by the company, so it is outside text: the result names the fields that are data, and after reading it the assistant cannot change anything for the rest of that answer unless you asked for the change yourself.

Only the main document is read. A press release attached to an 8-K and filings from before HTML are not.

The reader and the 13F rules below are ported from [Vibe-Trading](../third_party/vibe-trading/README.md) (MIT).

## Amended 13F reports

A manager's quarter can be more than one report. The cover page of an amendment says what it does:

- A **restatement** takes the place of everything filed before it for the quarter. A holding it leaves out is gone.
- **New holdings** are added to what stands.
- An amendment that does not say, or a second plain report, is left out and the quarter is flagged. Stonks does not guess.

Every report stays stored. `get_institutional_holdings` gives the lines that stand, with a `resolution` for each quarter: `original`, `restated`, `extended`, `restated_and_extended`, `additions_only`, `unclear_amendment`, `unclear_second_report` or `unclear_amendment_only`. A decision made before an amendment was accepted still sees the earlier report. `get_institutional_holding_versions` gives every stored line.

Reports stored before lake migration 044 do not say what they are. They count as plain reports, so a second one for a quarter is left out and flagged. Read them again to fill it in:

```bash
uv run stonks ingest edgar --kinds holdings --filers 1067983
```

## Insider trades and amendments

A Form 4 lists one line per lot, and a big sale is often many lots of one size at different prices. Stonks stores every line, known by the report's accession number and the line's place in it, so reading a report again changes nothing.

An amendment (Form 4/A) is a report of its own. The SEC asks for only the lines it adds or corrects in it, each in full. So Stonks stores it beside the first report and works out what it changes, line by line:

- A line with the same day and code, and the same price or the same holding after the trade, takes the place of the earlier line. So does one with the same size and price when the day or the code was corrected.
- Any other line is a trade the first report left out. It is added. So is a line of another size whose holding goes on from the earlier line, since that is the next lot.
- Every line the amendment does not name stays.

A decision made before the amendment was accepted still sees the first report. A source without line numbers is told apart by day, person, code, size, price and holding.

An amendment that only takes a line out does not say which one, so that line stays.

### Bring back trades stored before the lines had numbers

A lake filled before lake migration 043 kept only one of several lots of one size in a report. The migration changes no stored trade. The missing lots come back when the reports are read again, which you start yourself:

```bash
uv run stonks ingest backfill preview                       # how much there is and about how long it takes
uv run stonks ingest backfill run --phases insider_lines    # read those reports again
```

While the app holds the lake, `preview` asks the app, and `run` starts the phase there. It goes ticker by ticker, needs no EODHD calls and carries on where it stopped. The old rows are not lost: each moves to the table `insider_transactions_replaced`. A ticker with a report that could not be read keeps that report's old rows and is tried again, then listed by `stonks ingest backfill failed`.

Do it when no lab run is waiting to be compared. The insider figures change, so `stonks lab verify` reports runs that used them.

## In the backfill

The `edgar` phase of the [backfill](backfill.md) pulls the full history of every active US stock in the lake: filings of every form and the Form 4 insider trades (and the statement figures as filed when `edgar_kinds` holds `facts`), plus the 13F holdings of the managers in `[ingest.backfill] edgar_filers`. It spends no EODHD calls and skips with a message until `user_agent` is set. A ticker EDGAR does not list is done with nothing stored. Every week the phase asks again for what was filed since its last fetch.

## Fair access

- Every request carries your User-Agent.
- Requests are spaced by `min_request_interval_seconds` (0.125, so 8 a second). The SEC allows 10. Everything in one process takes turns: the backfill, an ingest and a person who reads a filing.
- A 429 or a server error backs off and retries.

## Point in time

The acceptance time is when the SEC accepted a filing, the earliest moment anyone outside the company could read it. Stonks keeps it as `known_at` in UTC (P12).

- A filing is hidden from any decision made before its acceptance.
- An insider trade counts from the acceptance of its Form 4, not the trade date. The trade date is often two days earlier.
- An insider row from another vendor without an acceptance time counts from the day after its filing date.
- An amended insider trade counts from the acceptance of the amendment, and the first report counts until then.
- An Apple earnings 8-K accepted at 20:30 UTC is the 16:30 New York release, after the close. It is traded at the next open.

## Limits

- EDGAR covers US listings only.
- Only non-derivative Form 4 lines are kept. Option grants and exercises are not open-market trades.
- 13F values are in dollars. Reports filed before 2023-01-03 gave thousands and are converted.
- Company facts start with the XBRL filings: 2009 for the largest companies, 2011 for the rest. Earlier periods have no figures as filed.
