# When EODHD is gone

Last reviewed: 2026-12-14

EODHD is the main data source. This page says what happens when its plan ends, its key is refused for days, or the company closes: what comes from it, what uses that data, what can take its place, and what stops. A failure of minutes or hours is in [Data stale or bad](runbooks/data-stale.md).

## The rules

```mermaid
flowchart TD
    A[EODHD gave no daily bars for a full session] --> B{Real money?}
    B -- yes --> C[Opens nothing new. Closes still go out]
    B -- no --> D{Fresh price from any source?}
    D -- yes --> E[Trades as usual]
    D -- no, for a position it holds --> F[Opens nothing new. Closes still go out]
    C --> G[EODHD bars are back: the halt lifts itself]
```

- **Nothing stored is lost.** No failure deletes or hides a stored row. Charts, backtests and lab runs work up to the last stored day and name that day.
- **Real money waits for EODHD.** When EODHD gave no daily bar for the last full session of every market a real-money portfolio trades, the portfolio opens nothing new. When one of several markets is lost, only its tickers wait. A bar from another source never opens a real-money position. The sources that may are in `[production.live] price_sources`.
- **Paper goes on** while any source has a fresh price.
- **No fresh price, no new positions.** A portfolio, paper or real money, that holds a ticker without a fresh price from any source opens nothing new. Its value shows the day of the last known price.
- **Closes always go out.**

A session counts as full once the daily prices job has run after its close, or 24 hours after the close when no job ran.

Where to see it: `stonks health` (`vendor_prices` and `price_fallback`), the halts list (an operational halt on the portfolio, opened by `service:vendor_loss`), and the Data page. The halt closes itself on the first health run or tick after EODHD bars arrive. `freshness` fails at once too, and stops new buys for paper as well only when the last bar is older than `max_bar_age_days` (4 calendar days). An admin can clear it, and it opens again at the next check while the bars are still missing.

## What to do

1. Read the reason: `uv run stonks health`, then the last ingest error on the Data page. HTTP 401 or 403 is the key or the plan. HTTP 402 is the daily call limit, which resets at midnight UTC.
2. Key or plan: renew it at EODHD, set the new key, run `uv run stonks ingest prices`, then `uv run stonks health`.
3. Gone for days: turn the fallback on so paper portfolios, charts and research stay current:

   ```toml
   [ingest.fallback]
   sources = { eodhd = "yahoo" }
   ```

   Admins get an alert for each run that used it, and each bar series keeps the name of its source. It is off by default.
4. Gone for good: choose a new source, compare it with the stored bars, and only then add it to `[production.live] price_sources`. This is the owner's decision. It lets real money open on that source.

## Moving one ticker to another source

The fallback fills a gap for a day. A move is for good: from then on the ticker's daily prices come from the new source, and EODHD is not asked for them, the backfill included (REQ-DATA-LOSS-6).

```bash
uv run stonks data source move AAPL.US --to yahoo --reason "EODHD dropped it"
uv run stonks data source list
uv run stonks data source decide 3 approve --reason "checked by hand"   # or refuse, or end
```

- The last 60 sessions both sources have are compared first, adjusted for splits and dividends. Every close within 0.5% makes the move active at once.
- A larger difference or too few shared sessions holds the move. An admin approves or refuses it with a reason. Until then nothing changes.
- When the new source gives no answer, the command says so and nothing is recorded.
- The jobs that fetch daily prices ask the new source. The backfill skips the ticker, so keep it in one of those jobs.
- `end` sends the ticker back to its first source.
- It covers daily prices only. A real-money portfolio still opens positions only on a source in `[production.live] price_sources`.

## What comes from EODHD

"Stops" means no new rows. What is stored stays and can be read.

| Dataset | Backfill phase | Source call | What uses it | Replacement | Without it |
|---|---|---|---|---|---|
| Daily bars | `daily`, `daily_topup` | `fetch_prices`, `fetch_bulk_eod` | Daily tick, portfolio values, charts, lab, backtests, screens, factors | Yahoo, through `[ingest.fallback]`. Not for new real-money positions | Real money opens nothing new. Without the fallback, paper stops opening too once prices are too old |
| Volume before splits | `daily_volume` | `fetch_prices` | Corrects volume stored before lake migration 042, only when a person asks | None. Yahoo volume is stored right from the start | Series not corrected yet keep too much volume before a split |
| Intraday bars | `intraday_1m`, `intraday_5m`, `intraday_1h` | `fetch_intraday_bars` | Intraday charts, lab and backtests | Yahoo, recent weeks only | Intraday research stops at the last stored bar |
| Live prices (websocket) | none | none | Intraday engine, live marks | Interactive Brokers stream, with an account and its market data | The engine and live marks stop |
| Company profiles | `fundamentals` | `fetch_metadata`, `fetch_metadata_parts`, `fetch_company_data` | Names, sectors, screens, sector limits | Yahoo, fewer fields | New tickers have no sector |
| Statements | `fundamentals` | `fetch_fundamentals` | Fundamental factors, value and quality strategies, screens | Yahoo, short history and no versions | Those strategies run on old statements |
| Analysts, holders, officers, shares, ESG, market value | `fundamentals` | `fetch_company_data` | Screens, factors, ticker pages | None | Figures stay as stored |
| Insider trades | `fundamentals` | `fetch_company_data` | Insider signals, ticker pages | SEC EDGAR, US only | Nothing new outside the US |
| ETF and fund holdings | `fundamentals` | `fetch_fund_holdings` | Look-through exposure | None | Look-through uses the last stored list |
| Dividends and splits | `actions` | `fetch_metadata_parts`, `fetch_company_data` | Adjusted prices, corporate actions, income and tax | Yahoo, through the nightly `ingest_metadata` job with `params.source = "yahoo"` or `stonks ingest metadata --source yahoo` | A new split or dividend is missed. Check held tickers by hand |
| Earnings, dividend and economic calendars | `calendars` | `fetch_earnings_calendar`, `fetch_dividend_calendar`, `fetch_economic_events` | Calendar page, earnings alerts, event strategies | None | No new events, no earnings alerts |
| IPO and split calendars | `calendar_extra` | `fetch_ipo_calendar`, `fetch_split_calendar` | Calendar page | None | No new events |
| Exchanges and symbol lists | `symbols` | `list_exchanges`, `list_symbols`, `list_tickers` | Ticker search, exchange universes, delisted flags | Yahoo lists a few exchanges only | New listings and delistings are missed |
| Identifiers (ISIN, CUSIP, CIK, FIGI, LEI) | `id_mapping` | `fetch_identifiers` | Broker matching, statement imports, tax files | None | New tickers have none |
| Exchange hours and holidays | `exchange_details` | `fetch_exchange_details` | Exchange pages | The calendars built into Stonks, which trading already uses | Trading is not affected |
| Index members and their history | `index_constituents` | `fetch_index_components` | Index universes, survivorship-free tests | A CSV import (`stonks universe import-index`), or the public S&P 500 list | Index universes stay at the last stored members |
| Exchange rates | `fx` | `fetch_fx_rates` | Values and tax in the base currency | None | Values in other currencies use the last stored rate, with its day |
| Macro indicators | `macro` | `fetch_macro_indicator`, `list_macro_indicators` | Macro filters, macro pages | Yahoo, a few market rates only | Macro filters run on old figures |
| US Treasury rates | `treasury` | `fetch_treasury_rates` | Yield curve, bond research | None in Stonks | The curve stays as stored |
| News and sentiment | `news` | `fetch_company_data` | News feed, sentiment signals | None | No new stories or scores |
| Past trades of US listings | none | `fetch_trades` | Fills of intraday backtests, charts in bars of seconds | None in Stonks. The price stream's own trades are kept when it is set | No new past days. The stored ones stay, and fills use the bars |
| Option quotes | none | `fetch_option_quotes` | Options research | Interactive Brokers chains for live options | Options backtests stop at the last stored day |
| Call usage | none | `fetch_usage` | The backfill's daily budget | Not needed | Nothing to count |

These backfill phases need no EODHD plan and go on:

| Phase | Source |
|---|---|
| `edgar` | SEC EDGAR: filings, insider trades, large holders |
| `insider_lines` | SEC EDGAR: insider reports read again line by line, only on request |
| `borrow` | Interactive Brokers short stock files |
| `tvl` | DefiLlama |

## Yearly review

Once a year, and when a source or dataset is added:

1. Read each row against the code and the vendor's current plan.
2. Check that the fallback still works: `uv run stonks ingest prices --source yahoo --tickers AAPL.US` on a scratch lake.
3. Set the "Last reviewed" date above.

`uv run python -m tools.vendor_loss_check` fails when a backfill phase or an EODHD call has no row here. CI runs it. A release also fails when the review is more than 365 days old.
