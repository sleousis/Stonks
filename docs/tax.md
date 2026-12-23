# Currency and tax

Each portfolio has a base currency. Values, P&L and tax files are shown in it. Roadmap 20.5. Code: `src/stonks/fx/`, `src/stonks/tax/`, `src/stonks/app/tax.py`.

This is not tax advice. The files help you or your accountant file. Check them before you use them.

## Base currency

- Set it when you create a portfolio, or later with `PUT /api/tax/settings` or `stonks tax settings --base-currency EUR`.
- Cash is taken as already in the base currency. A deposit or withdrawal in another currency is converted when you record it, and its rate is kept on the row (see "Returns and cash flows" in `operations.md`).
- An instrument with no currency in the lake is taken to trade in the base currency.

## One home per setting

The tax settings hold the jurisdiction and whether wash sales apply. The portfolio holds the base currency. A live portfolio's account profile reads all three from there, and saving a profile writes the jurisdiction and base currency there. The profile's own `wash_sale_mode` only says what the pre-trade guard does when wash sales apply: `warn` or `block`. Turn wash sales off here and the guard is off too. While a portfolio trades real money (`live_small` or `live_scale`), the jurisdiction and base currency are locked here like the profile.

## FX rates

Rates are in the lake table `fx_rates`. One row per pair and day: how many units of the quote currency one unit of the base currency buys at the close.

```bash
uv run stonks ingest fx                                              # the pairs the portfolios need
uv run stonks ingest fx --pairs EURUSD,GBPUSD --since 2024-01-01     # the pairs you name
```

The `ingest_fx` job does the first one every day at 02:30 UTC. It takes the currency of every holding and of every ticker traded in the last 31 days, and loads one pair against USD for each currency and base currency. A new pair gets its whole history, a stored one the last 10 days. While every holding is in its portfolio's base currency the job skips. `stonks health` has one check, `fx_rates`: one warning names every pair with no rate or only an old one. It never halts trading.

**Old rates.** A rate more than 5 business days older than the day it converts is stale. The figure then shows the day of the rate and says it is old. In the API that day is in `fx_stale_day`, and `GET /api/fx/rate` gives `rate_day` and `stale`. A tax file names the rate in the row's `stale_rate` cell.

**Revised rates.** Every value a vendor sends is kept in `fx_rates_versions` with `known_at`, the time Stonks first saw it. Past values and P&L use the settled rate: the last value seen within 7 days of the rate's day, or else the first one seen. A revision months later changes no past figure. Tax files use the rates known when the year's first file was made (see "A closed year stays as it was made").

EODHD serves them (`EURUSD.FOREX`). To convert on a day, Stonks takes the latest rate on or before that day. It uses the inverse pair when only that one is stored, and a cross through USD when needed. London prices in pence (`GBX`) count as GBP / 100. Orders, stops and the portfolio view show London prices in pounds, and a manual limit for a London stock is in pounds too. Tax files, the tax preview, the journal and TCA do the same: a London trade's money is in pounds, and the closes it is valued at are turned from pence into pounds. An imported trade a statement prices in pence is turned into pounds too.

A missing rate is never guessed. The amount stays unconverted, the base total is empty, and `fx_missing` names the currency. `GET /api/fx/rate?base=EUR&quote=USD` shows the rate Stonks would use.

## What is converted

| Where | Field | How |
|---|---|---|
| `GET /api/portfolio` | `market_value_base`, `positions_value_base`, `total_value_base` | each holding at the rate of its price day |
| `GET /api/pnl` | `base_rows` | each day's holdings at that day's close and rate, cash as is |
| `GET /api/insights` | `total_value_base` | holdings at the latest rate |
| `GET /api/tca/summary` | `groups_base` | each order at the rate of its decision day |

Existing fields keep their meaning: they are not converted.

## A closed year stays as it was made

The first tax file you make after a year has ended fixes the year's data: the exchange rates and corporate actions (splits and dividends) known at that moment. Every later file of that year, the pack and the year's estimate use the same data. The file says so in a note.

- **What came later** is left out. `GET /api/tax/year/data?year=2025` and the Tax page list the corporate actions that reached the portfolio since.
- **Rebuild** takes the newest data: `POST /api/tax/year/rebuild?year=2025`, `stonks tax rebuild --year 2025` or the button on the Tax page. The next files name each corporate action the rebuild added. It is in the audit log.
- A missing exchange rate that is loaded later also waits for a rebuild.
- Your own changes show at once: tax settings, lot picks, and fills you import.
- The year that still runs always uses the newest data.

Each file is also kept as it was made, with the settings it used: `GET /api/tax/files`, `stonks tax files`, or **Files made before** on the Tax page. Download one and it is byte for byte the first one. A file that comes out the same is kept once.

Code: `src/stonks/app/tax_files.py`, state migration `131` (`tax_year_data`, `tax_files`).

## Before you change a setting

`GET /api/tax/settings/preview?lot_method=specific` or `stonks tax settings --lot-method specific --preview` lists the past sales the change computes again, each with its gain before and after, and each year's estimated tax. Nothing is saved. The Tax page shows the list before it saves. Sales are compared per ticker and day. The list holds the newest 100 and counts the rest.

## Realized gains

`GET /api/tax/exports/gains?year=2025` or `stonks tax gains --year 2025`. One row per lot sold in the year.

- **Which trades count**: Stonks' own, those of a CSV import and those a broker sync brought. A trade that arrives twice counts once. A broker sync may start after you bought: the sale then has no purchase and reads as a short sale. The file names those tickers, and importing the older statements fixes them.
- **FIFO** by default: a sale closes the oldest lots first.
- **Specific lots**: set `lot_method` to `specific`, then pick the lots each sale closes with `PUT /api/tax/lots/picks`. What you did not pick is closed FIFO.
- Fees are in the cost of a buy and come off the proceeds of a sale.
- **Holding period**: long when held more than one year, else short.
- **Short sales**: a sale beyond what you hold opens a short. A later buy covers it. The gain is realized at the cover and is always short term.
- **Base amounts**: the cost at the purchase day's rate, the proceeds at the sale day's rate.
- **Options**: a contract's price is per share, so its cost and proceeds count the multiplier (100 for a standard contract).
- **Assigned and exercised options**: the option is not a gain of its own. Its premium, fees included, moves into the shares it delivered, and those shares are acquired (or sold) on that day. See below.
- **Holdings exports**: shares a holdings export (such as the DEGIRO Portfolio file) lists that no imported trade bought are held from the export's day, at an unknown cost. Shares sold before that day that no trade bought are held from the day before the sale. Selling them closes those shares on the sale's day, never opens a short. Every export counts: what a later one no longer lists has left the book. The export's day is no purchase, so wash sale, same day and 30 day rules never match it, and the holding period stays empty. Their cost and gain cells stay empty and the gap column says why. The year's estimate and the trade preview leave them out and say so, and the tax pack README names the tickers. Import the trades that bought them to fill the cost.

### Premiums and the shares they became

| What happened | Effect on the shares |
|---|---|
| You exercised a call | What it cost is added to the cost of the shares |
| Your short put was assigned | What it brought in comes off the cost of the shares |
| You exercised a put | What it cost comes off the proceeds of the shares |
| Your short call was assigned | What it brought in is added to the proceeds of the shares |

Example: you sell a put at a strike of 100 for 2.00 and are assigned. The 100 shares cost 98.00 each plus the fee, not 100.00. An option that expires, or that you close, is a gain or loss of its own. The premium converts to the base currency at the rate of the day the shares moved. The portfolio page's average cost and the journal use the same rule. So does UK share matching: the shares join the matching at the price with the premium in it. Some countries tax the premium on its own, so check the file with your adviser.

## Wash sales (US)

With jurisdiction `us` and `wash_sales` on (the default), a loss is disallowed when you buy the same ticker within 30 days before or after the sale. Only the part covered by the replacement shares is disallowed. That amount moves into the replacement's cost, so you get it back when you sell those shares. Each replacement share is used once.

Not covered: covers of short sales, and carrying over the holding period of the sold lot.

## EU

No wash sale adjustment. Lots close FIFO or by your picks.

## UK share matching

Jurisdiction `uk`. HMRC does not let you pick lots, so the lot method and the picks have no effect. Each sale finds its cost in this order:

1. **Same day**: shares bought that day. All buys of a day count as one buy, all sales as one sale.
2. **30 days**: shares bought in the 30 days after the sale, earliest first.
3. **Section 104 holding**: the average cost of every other share you hold.
4. A short sale takes the next later buy. Until then it shows as an open short.

The gains file has one row per sale day and rule, named in `matching` (`same_day`, `thirty_days`, `section_104`, `later_buy`). A section 104 row has no `acquired` day, and no UK row has a holding period. The cost in the base currency uses the rate of each purchase day. When the shares were paid in more than one currency, only the base amounts are filled in.

- A sale near the end of a year can change after a buy in the next 30 days. Make the file again after that.
- A year here is the calendar year, not the UK tax year that starts on 6 April.
- Splits are handled. Rights issues, takeovers and the rules for non-residents are not.

The tests use HMRC's own examples (CG51560, CG51590, helpsheet HS284). Code: `src/stonks/tax/uk_shares.py`.

## Cyprus

Jurisdiction `cy`. Cyprus exempts gains on the disposal of listed securities from income tax, so they are not in the estimate: the year view and the trade preview show the gain, mark it exempt and name the rule. A Cypriot tax adviser should confirm which exchanges count as recognised.

**Crypto** is not a listed security. Gains on crypto sold from 2026 are taxed at a flat 8% (`[tax] crypto_rates`, by start year) in a total of their own: `crypto_gain`, `crypto_tax` and `crypto_rate` in `GET /api/tax/year`, never in the other figures. A crypto loss only lowers the crypto gains of the same year. In the gains file those rows have `asset_class` `crypto`, and a note gives their total. Sales before 2026 stay as they were. Stonks knows crypto by the instrument's asset class or a `.CC` ticker.

Dividends carry the Special Defence Contribution (SDC) when the owner is domiciled in Cyprus: 17% up to 2025, 5% from 2026 (`[tax] sdc_rates`, by start year). A non-domiciled owner pays none. Each portfolio records its owner's domicile (`domicile`, default `non_domiciled`); a change is audited and the dividend view follows at once. `GET /api/tax/dividends?year=2025` or `stonks tax settings --jurisdiction cy --domicile domiciled`.

Cyprus is in the EU, so the account rules (key information documents, short disclosure) apply the EU rules.

## Rates by year

`[tax.rates.<jurisdiction>]` holds a short-term and a long-term rate. Add `[tax.rates.us.years.2024]` with its own pair to change them from that year on. A year's estimate uses the rates of that year.

## Dividends

`GET /api/tax/exports/dividends?year=2025` or `stonks tax dividends --year 2025`. From the corporate action ledger: gross is the amount per share times the shares held, net is the cash credited, and withholding is the difference.

`source_country` is the country that withheld the tax, and a note gives the total per country, so you can claim a treaty credit. It comes from the ISIN, or else from the country in the instrument's profile. The ISIN of a depositary receipt (ADR) names the bank's country, so there only the company's address counts. When nothing says, the cell is empty and the total says "country not known". `GET /api/tax/dividends` has the same totals in `countries`.

Deposits and withdrawals are not income. They are recorded as cash flows and taken out of the returns (see "Returns and cash flows" in `operations.md`).

## Open lots

`GET /api/tax/exports/lots?as_of=2025-12-31` or `stonks tax lots --as-of 2025-12-31` (default today). One row per lot still held at the end of the day, from the same replay as the gains file, so your lot method and picks decide which lots earlier sales closed.

- **Cost basis**: what the lot cost, fee and any wash sale basis moved onto it included. For a short lot it is what the short sale brought in, less its fee.
- **Days held**, the **holding period** on that day, and **long term on**, the first day a sale would be long term (empty for a short).
- **Price, market value and unrealized gain** at the latest close on or before the day, empty when there is no price. A short gains when the price falls.
- Splits up to the day rescale the lots, even when no later trade came.
- **Base amounts**: the cost at the purchase day's rate, the market value at the report day's rate.

## Yearly tax pack

`GET /api/tax/exports/pack?year=2025`, `stonks tax pack --year 2025` or **Tax pack (ZIP)** on the Tax page. One ZIP with:

- `gains`, `dividends` and the `open-lots` at 31 December. For the year that still runs, the open lots are today's.
- `fees`: commissions of your trades (`in_gains` is `yes`, the gains file already counts them), fee lines from a broker sync or an import, and borrow fees of a paper book.
- `interest`: above 0 when you received it, below 0 when you paid it.
- `README.txt`: what each file holds, the base currency, and how many rows have no base amount because no exchange rate is stored.

## Before you trade

`GET /api/tax/preview?ticker=AAPL.US&side=sell&quantity=10` (the order ticket and each waiting draft show it). It replays your fills with the trade added last, under your lot method, and shows:

- The lots a sell closes, each with its holding period and gain.
- The realised gain, short and long term.
- The estimated tax at your rate, the after-tax proceeds, and how much the trade changes this year's tax.
- A US wash sale warning: a loss disallowed by a recent buy, a loss a buy back within 30 days would disallow, or a buy within 30 days of a loss sale.

The price is yours or the latest close. Fees are left out. `GET /api/tax/year` gives the gains realised this year and the tax owed on them, in the base currency. Losses offset gains within each term first, then across terms.

The rates are yours to set, one pair per jurisdiction. They are an estimate, not tax advice:

```toml
[tax.rates.us]
short_term = 0.32   # held one year or less
long_term = 0.15    # held longer
```

## What every tax file says first

Each tax CSV, also inside the yearly pack, opens with at least four note rows. Each is one cell that starts with `#`.

1. It is an estimate for you or your adviser. It is not a tax filing and not tax advice.
2. The rules it used: jurisdiction, tax year or day, base currency, lot method or UK share matching, US wash sales, which FX day each amount uses, and what the jurisdiction's estimate leaves out.
3. The jurisdictions Stonks supports: United States (us), European Union (eu), United Kingdom (uk) and Cyprus (cy). Any other is not supported.
4. How many rows have a missing amount. A missing price or FX rate leaves the cell empty and the row's `gap` cell says what is missing. Nothing is guessed.

Then, when they apply: how many rows use an old exchange rate, the crypto total (gains, Cyprus), the tax withheld per country (dividends), and which market data the file uses.

The header row comes after the notes. A spreadsheet shows the notes as text. A script can skip rows whose first cell starts with `#`. Text cells that a spreadsheet would run as a formula start with `'`.

The tax views (`GET /api/tax/year`, `/dividends`, `/preview`, `/settings`) carry the same first sentence in `notice`. Settings also give `coverage` (what the jurisdiction's estimate leaves out) and `supported`.

## CSV columns

Gains: `ticker, lot_kind, quantity, acquired, disposed, holding_period, currency, proceeds, cost_basis, wash_sale_disallowed, gain, base_currency, proceeds_base, cost_basis_base, wash_sale_disallowed_base, gain_base, open_fill_id, close_fill_id, matching, gap, asset_class, stale_rate`.

Open lots: `ticker, lot_kind, quantity, acquired, days_held, holding_period, long_term_on, currency, cost_per_share, cost_basis, wash_sale_adjustment, price, market_value, unrealized_gain, base_currency, cost_basis_base, market_value_base, unrealized_gain_base, open_fill_id, matching, gap, stale_rate`.

Dividends: `ticker, ex_date, quantity, per_share, currency, gross, withholding, net, base_currency, gross_base, withholding_base, net_base, gap, source_country, stale_rate`.

Files are sent with `Cache-Control: no-store`.

Fees: `day, source, ticker, description, currency, amount, base_currency, amount_base, in_gains, gap, stale_rate`.

Interest: `day, source, description, currency, amount, base_currency, amount_base, gap, stale_rate`.

Text that a spreadsheet would run as a formula is escaped in every file.

## Who can do what

Reads need your own portfolio (another person's is a 404). Changing settings and lot picks needs `portfolio.manage` and writes an audit row.
