# Look inside your funds

A fund such as SPY or QQQ holds hundreds of companies. Stonks can count a
fund as the companies it owns, so you see your real weight in a name, a
sector or a country. Your real Apple weight counts AAPL plus its share of
SPY and QQQ.

```mermaid
flowchart LR
  V[Vendor fund list] -->|stonks ingest funds| L[(fund_holdings)]
  L --> I[Insights: Inside your funds]
  L --> R[Sector cap with look_through]
```

## Get the lists

```bash
uv run stonks ingest funds --tickers SPY.US,QQQ.US
```

- The EODHD source reads the `ETF_Data` block of its fundamentals endpoint.
  Other sources can add `fetch_fund_holdings` behind the `DataSource` seam.
- Each fund is one unit of the data update. A fund the source has no list
  for counts as failed, and the run goes on.
- Weights are stored as fractions (0.07 is 7%). Countries are ISO codes
  (`US`, `NL`).

Once a week, on Saturday, the `ingest_funds` job fetches the list of every
fund held in any portfolio. It needs a paid EODHD plan, because the free one
has no lists (`[ensure.plans] eodhd`). To run it now:
`uv run stonks schedule run-now ingest_funds`.

## Point in time

The `fund_holdings` table keeps every list with two dates:

- `as_of`, the day the vendor says the list describes, never later than
  the day Stonks fetched it.
- `known_at`, when Stonks first stored the row. A re-run never moves it.

A read on a day takes, per fund, the newest list Stonks already had by the
end of that day (principle P12). So a list fetched today never changes what
a past day saw.

A vendor can also revise a list it already sent. Each change is kept in
`fund_holdings_versions` (DuckDB 025) with its own `known_at`:

- A new weight for the same list shows only from the time Stonks stored it.
- A re-fetch is the whole list. A holding that is missing from it gets a
  `removed` version and leaves the list from then on. Days before still
  see it.

## In insights

The Insights page has an "Inside your funds" panel. It shows single names,
sectors or countries, each with the part held directly and the part held
through funds. It reads `GET /api/insights/look-through`, and the MCP tool
is `get_look_through`.

- Each list shows its own date. A list more than 120 days old is marked
  stale, because the fund has published a newer one since.
- A fund with no list stays whole, so the numbers match the plain
  allocation.
- A synced holding with no matching ticker is listed as not looked
  through, with its value. It counts whole as one name and is never dropped.
- Every value and share is in the portfolio's base currency. A holding with
  no exchange rate to it is left out and named.
- Fund lists often leave out small holdings. That rest shows as "Not in the
  fund lists".
- A holding's sector and country come from `instruments` when Stonks knows
  the company, so direct and fund holdings use the same labels.

## In what moves together

The page [What moves together](moves-together.md) splits the risk of a fund
into its companies with the same lists.

## In the sector cap

The sector cap rule can count fund holdings too. It is off by default:

```toml
[production.risk.rules.sector_cap]
max_weight_per_sector = 0.3
look_through = true
```

- A stock buy then sees the tech already held inside SPY.
- A fund buy is capped by each sector it adds to.
- The plain cap still applies, so turning it on only ever tightens. A
  portfolio or strategy override can turn it on, never off.
