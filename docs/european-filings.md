# European yearly reports

Listed companies in the EU and the UK file their yearly report in a format a computer can read. [filings.xbrl.org](https://filings.xbrl.org) collects them, is free and needs no key. Stonks can read the yearly figures from it (REQ-LEAD-HIST-14).

```bash
uv run stonks ingest europe [--tickers MC.PA,ULVR.LSE --since 2022-01-01]
```

With no tickers it reads every company outside the US whose LEI the lake knows. The LEI comes with the company's details (`stonks ingest metadata`).

```mermaid
flowchart LR
  I[Index file per year] --> M[Reports of your companies, by LEI]
  M --> F[Figures of each report]
  F --> V[(european_fact_versions)]
  V --> P[A decision sees a figure from the day after the index added it]
```

- **When a figure counts.** Only the day the index added the report is certain, so a figure is used from the next day on, never from the filing date. The index sometimes adds a report months late, and then the figure counts late too.
- **Corrections.** A later report that gives another value for the same year adds a version. The old one stays, and a past date still sees it. A report of an older year that arrives late corrects nothing.
- **Which figures.** Whole-company yearly figures and year-end balances with a standard IFRS name, in the currency of the report. A figure split by segment or region is left out.

In code, `PointInTimeLake.get_european_facts` gives the versions known at a decision, and `latest_european_facts` keeps the newest of each figure. Screens and factors do not read them yet: they compare statement figures with those of the data vendor, and the two may use different currencies and names.

## Limits

- The index is not complete. It has nothing from Germany and Ireland, and no figures for a report it could not read.
- The format starts with years that ended in 2020.
- The site can take half a minute to answer. If you read it often, set `[sources.european_filings] user_agent` to a name with a contact, as the site asks.
