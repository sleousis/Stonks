# Block 1: Ingestion (APIs to lake)

## Purpose

Pull market data from vendor APIs and upsert it into the DuckDB lake. The block knows nothing about strategies, backtests or trading.

## Module layout

```
src/stonks/ingest/
├── sources/
│   ├── base.py          # DataSource ABC and DataSourceError
│   ├── registry.py      # source id -> configured DataSource (--source)
│   ├── eodhd.py         # EODHD: prices, intraday, statements, metadata, macro, exchanges
│   ├── yahoo.py         # Yahoo Finance (wraps yfinance): prices, intraday, splits, dividends, basic profiles
│   └── defillama.py     # DefiLlama: DeFi TVL per chain (no key)
├── backfill/            # resumable full backfill: phases, budget, runner (docs/backfill.md)
├── pipeline.py          # IngestPipeline: fetch, validate, upsert, record the run
├── quality.py           # BarQualityChecker: quarantine bad bars, warn on odd ones
├── quality_config.py    # DataQualityConfig and fallback settings
├── metadata_bundle.py   # MetadataBundle returned by fetch_metadata
├── name_mapper.py       # vendor key -> canonical column renamer
├── redact.py            # keeps API keys out of logged errors
└── schemas.py           # canonical pydantic row models
```

## `DataSource` contract

Three methods are required. The rest are optional and default to "nothing" (or, for TVL, an `UnsupportedCapabilityError` that the pipeline counts as a soft fail).

```python
class DataSource(ABC):
    source_id: str                                   # "eodhd", "yahoo", "defillama"
    def list_tickers(self, exchange: str) -> list[str]: ...                  # required
    def fetch_prices(self, ticker, since=None, until=None) -> Iterable[RawPriceBar]: ...   # required
    def fetch_fundamentals(self, ticker) -> FinancialStatementsBundle: ...   # required
    def fetch_metadata(self, ticker) -> MetadataBundle: ...                   # optional
    def fetch_intraday_bars(self, ticker, interval, since=None, until=None): ...  # optional
    def list_exchanges(self) -> Iterable[ExchangeInfo]: ...                   # optional
    def fetch_macro_indicator(self, country_iso, indicator): ...             # optional
    def fetch_chain_tvl(self, chain, since=None) -> Iterable[DefiTvlRow]: ... # optional
```

- A source is a thin client. It parses vendor JSON into canonical rows and maps vendor names to domain names. Vendor types never leave the module.
- Keys, URLs, timeouts and retries come from `[sources.<id>]` in the config. Keys come from the environment only (`EODHD_API_KEY`).
- Each request retries with backoff.

## `IngestPipeline`

```python
pipe = IngestPipeline(source, lake, quality=None, fallback=None, notifier=None)
pipe.run_prices(tickers, since, until)
pipe.run_intraday_bars(tickers, interval, since, until)
pipe.run_fundamentals(tickers)
pipe.run_metadata(tickers)
pipe.run_macro_indicators(...)
pipe.run_defi_tvl(...)
```

- Every run opens an `ingest_runs` row and closes it with `tickers_ok`, `tickers_failed` and a status: `ok` (all passed, or an empty batch), `partial` (some failed), `error` (all failed). An ingest job in the app whose run failed for every ticker ends as failed with the reason.
- An intraday range longer than one vendor request may span (EODHD: 120 days of 1m, 600 of 5m, 7,200 of 1h) is fetched and stored one request at a time, oldest first (`ingest/spans.py`). If one fails, the ticker counts as failed and the bars before it stay.
- A failing ticker is logged and counted. It never stops the run.
- Writes are upserts, so a rerun is safe.
- Bar runs validate every batch before it reaches the bar store (see [Data quality](#data-quality)) and store a summary in `ingest_runs.quality_json`.
- With a `fallback` source, a ticker whose primary fetch soft-fails is retried once on the fallback. The CLI does not pass a fallback yet.

```mermaid
sequenceDiagram
    participant CLI as stonks ingest
    participant Pipe as IngestPipeline
    participant Src as DataSource
    participant Q as BarQualityChecker
    participant Lake as DuckDBLake
    CLI->>Pipe: run_prices(tickers, since)
    Pipe->>Lake: open ingest_runs row
    loop per ticker
        Pipe->>Src: fetch_prices(ticker)
        Src-->>Pipe: canonical rows
        Pipe->>Q: check batch
        Q-->>Pipe: clean rows, quarantined rows, warnings
        Pipe->>Lake: upsert_bars(clean) and quarantined_bars
    end
    Pipe->>Lake: close run (ok, failed, status, quality_json)
```

## Data quality

`BarQualityChecker` runs on every `ingest prices` and `ingest intraday` batch.

- Rows that cannot be right (missing or non-positive prices, high below low, close outside the range, duplicate timestamps, one-bar spikes that revert) go to `quarantined_bars`, not `bars`.
- Findings that can be real (large moves that stick, stale or flat series, zero-volume streaks) are warnings only.
- The split calendar is checked against prices. A recorded split with no matching price jump is an `unconfirmed_split` warning. A jump that matches a common split ratio (2, 3, 4, 10 and so on, or the reverse) with no split record is an `unrecorded_split` warning.
- A bulk day is checked across the exchange. When at least `stale_bulk_share` (default 80%) of the tickers repeat the close of the day before, the vendor most likely sent yesterday's file again. An on-demand refresh then fetches those tickers one by one, and the backfill top-up fails the day so it is fetched again later. Fewer than `stale_bulk_min_tickers` (default 50) tickers are not judged.
- Streamed 1m bars (off by default) pass the same checks before the bar store. The writer keeps the last bars it wrote as history for the spike rule, and rejected bars go to the same `quarantined_bars` table with no run id.
- Every source refuses an answer that is too big for its ticker (`[sources.guard]`). A JSON answer over `max_answer_bytes` (default 256 MB) is refused before it is parsed. A bar answer with more rows than its date range can hold (twice the calendar days, or twice the bars a day holds for intraday, plus 5) is refused. A bulk day drops only the tickers with too many rows. Yahoo goes through `yfinance`, so it gets the row limit but not the byte limit.
- The thresholds are the `DataQualityConfig` defaults. The `[ingest.quality]` table is not read from the config file yet.
- Only an admin can release a quarantined bar into `bars`, with a reason, and the release is audited (list them with `stonks data quarantine list --ticker T --start D --end D --reason R`, on Data quality or with the MCP tool `list_quarantined_bars`, then `stonks data quarantine release ID --reason ...` or `POST /api/data/quarantine/{id}/release`). Quarantined bars and ingest run rows are kept 2 years ([retention.md](../retention.md)).
- A ticker that raises an error no vendor explains (a code bug) fails only that ticker. The run ends `partial` and the admins get an alert naming the error (REQ-DATA-ING-7).

Details and triage: [runbooks/data-stale.md](../runbooks/data-stale.md).

## Sources

| Source | Serves | Key |
|--------|--------|-----|
| `eodhd` (default) | Daily and intraday bars, statements, metadata, macro, exchange lists | `EODHD_API_KEY` |
| `yahoo` | Daily and intraday bars, splits, dividends, basic profiles. Equities and crypto only. | none |
| `defillama` | DeFi TVL per chain | none |

EODHD free tier: daily prices only, one year back. Paid endpoints return HTTP 403, which the client raises as `EodhdFreeTierError` (no retries).

Add a source: write `sources/<vendor>.py`, add a factory to `_FACTORIES` in `sources/registry.py` and a `[sources.<id>]` config model. Nothing else changes.

## CLI

Every command below except `aggregate` takes `--source eodhd|yahoo|defillama` (default `eodhd`; `tvl` defaults to `defillama`).

```bash
uv run stonks ingest exchanges
uv run stonks ingest prices --tickers AAPL.US,MSFT.US --since 2025-05-01 [--until ...]
uv run stonks ingest prices --exchange US
uv run stonks ingest prices --asset-class crypto
uv run stonks ingest fundamentals --tickers AAPL.US
uv run stonks ingest metadata --tickers AAPL.US
uv run stonks ingest intraday --tickers AAPL.US --interval 5m --since 2026-09-01
uv run stonks ingest macro --countries USA,DEU --indicators real_gdp_total
uv run stonks ingest tvl --chains ethereum,solana --since 2025-01-01
uv run stonks ingest aggregate --tickers AAPL.US --from 1d --to 1w
uv run stonks ingest all-intervals --tickers AAPL.US --since 2025-01-01
```

`aggregate` builds a coarser interval from bars already in the lake. `all-intervals` pulls daily and intraday bars and builds the usual aggregates in one go.

`uv run stonks ingest backfill run|status|retry` fills the lake with everything an EODHD All-in-one plan offers, plus SEC EDGAR, IBKR borrow rates and DefiLlama TVL outside the budget, resuming across days inside a call budget. See [backfill.md](../backfill.md).

## Asset classes

The closed set is `equity`, `crypto`, `commodity`, `bond` (`core.types.AssetClass`). EODHD puts the class in the ticker suffix:

| Asset class | Suffix | Example |
|-------------|--------|---------|
| equity | a real exchange (`US`, `LSE`, `XETRA`, ...) | `AAPL.US` |
| crypto | `CC` | `BTC-USD.CC` |
| commodity | `COMM` | `GC.COMM` |
| bond | `GBOND` | `US10Y.GBOND` |

- `classify_asset_class(ticker)` is the one place that decides the class.
- `--asset-class crypto` resolves to `--exchange CC` (and so on). `equity` has no single exchange, so it needs `--exchange` or `--tickers`.
- Mixing classes under one `--asset-class` fails fast and names the ticker.
- `ingest fundamentals` rejects non-equity tickers: statements are equity-only.
- For non-equity tickers, `fetch_metadata` fills the class profile table (`crypto_profiles`, `bond_profiles`, `commodity_contracts`).

## Testing

Pipeline tests use `FakeDataSource` (canned data) and never touch the network. Vendor parsers are tested on captured fixtures. Live contract tests live in `tests/integration/live/` behind `@pytest.mark.live` and `STONKS_RUN_LIVE_TESTS=1`.
