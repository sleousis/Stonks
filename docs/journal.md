# The round-trip journal

The journal turns a book's fills into trades you can review. It works for
paper and live portfolios alike (roadmap 23.3).

```mermaid
flowchart LR
  F[fills and orders] --> P[FIFO pairing per ticker]
  O[synced and imported trades] --> P
  B[daily bars] --> X[excursions]
  S[stop sources] --> R[R multiple]
  P --> T[trades and legs]
  X --> T
  R --> T
  T --> C[P&L calendar]
  T --> G[results by group]
  A[your review] --> G
```

## What a trade is

- A trade starts at the fill that opened it. Its id is that fill's id.
- Trades a broker sync or a CSV import brought in pair the same way and
  count as your own (`manual` sleeve). Each says where it came from:
  `source` is `stonks`, `broker` or `import`. Its id is 1000000000000 plus
  the id of the synced or imported row, so it never meets a fill's id.
- A synced or imported trade that a Stonks fill already holds (same ticker,
  side, quantity and day) is not counted twice. Neither is a CSV row that a
  broker sync also brought.
- Shares a holdings export lists that no trade explains open a trade at the
  export's price at the end of its day (`source` is `import`). Selling them
  closes that trade, so its P&L counts from the export's day. Shares sold
  before the export that no trade bought open the day before that sale, at
  the sale's price. Tax never uses these prices: there the cost stays unknown
  (docs/tax.md). Such a trade takes a review once the trades that bought the
  shares are imported.
- Each closing fill is a leg. A partial exit is its own leg, and what you
  still hold is the last, open, leg.
- Lots pair first in, first out per ticker, long and short. Splits and
  dividends applied to the book count.
- A trade belongs to the strategy whose order opened it. Your own orders
  form the `manual` sleeve, so hand trades stay apart.
- Option contracts count with their multiplier, and an open one is marked at
  its latest stored quote. An option that was assigned or exercised made no
  P&L of its own: its premium is in the entry or exit price of the shares it
  became (`premium_to_shares` says how much), and it counts as neither a win
  nor a loss. The round trips CSV has both columns.

## The figures

| Figure | Meaning |
|---|---|
| Holding time | Days from the entry fill to the exit fill, or to now |
| Worst move (MAE) | The furthest the price went against you while held, from the daily bars |
| Best move (MFE) | The furthest it went for you |
| R multiple | P&L over the money at risk at your first stop |
| Exit efficiency | Where the exit sits in the range the trade saw: 0 the worst price, 1 the best |
| Exit | Stop, strategy signal, no new pick, risk rule, halt, or by hand |

Only your own order reads "by hand". An exit a risk rule made reads "risk
rule", even when its order carries no recorded reason (an order with no
strategy, or a `risk.<rule>` client id). A flatten order under a halt reads
"halt".

The trade page shows the price while the trade was held, from 10 days
before the entry to 10 days after the last exit. B marks a buy, S a sell,
and a dashed line shows the first stop.

With daily bars the entry day's whole range counts.

Worst move, best move and exit efficiency need a daily bar on the entry
day, on the exit day, and no gap longer than 5 days between (a long
weekend). Otherwise they stay empty and `excursions_missing` says why:
`no_bars` when no daily bar falls inside the trade (the ticker may have
bars on other days), `partial_bars`, or `other_currency` when an imported trade is
priced in another currency than the bars. They are never worked out from
part of the bars.

An open leg is marked at the latest close, and `mark_date` is that close's
day. With no close stored it is marked at its last fill and `mark_date` is
empty. Open legs stay out of win rate, average R and the calendar until
they close.

## Where the stop comes from

Stop sources are in `journal/stops/`. Each is one module, found at start.
The first that finds a stop wins.

1. `order_plan`: a stop written on the opening order (`stop_price` in its
   decision context), such as the manual ticket's trade plan.
2. `protective_stop`: the first protective stop Stonks placed for the entry.

A stop on the wrong side of the entry is ignored. With no stop the trade has
no R.

## Your review

On each trade you can set tags, mistakes, a playbook, whether you followed
the plan, and a short note. A playbook is a setup you trade, with its rules.
Playbooks are yours alone. Results then split by any of these.

A review stays with its trade id. When the trade goes away, for example
because the import that brought it was undone, the review is kept as
orphaned. The Trades tab lists it under "Reviews of trades that are gone"
with its ticker and dates, and it never shows on another trade.
`GET /api/journal/orphaned-reviews`.

Each save of a review is a new version with who saved it and when. An
earlier version is never changed. The trade page lists them under "Earlier
versions". `GET /api/journal/trades/{trade_id}/review-history`.

Limits: one person keeps at most 200 playbooks, archived ones included. A
portfolio has at most 500 distinct tags and 500 distinct mistakes. A save
past a limit is refused, and the refusal names the limit.

## Filters

The trades list, the calendar and the results take the same filters: date
range (`since`, `until`), `status` (trades only), `ticker`, `sleeve`,
`origin`, `side` (long or short), `outcome` (win or loss, closed trades
only), `tag`, `mistake`, `playbook_id`, `plan` and `series`. The console
keeps them in the page address, so a reload or a shared link shows the
same list.

## Results

Each group shows closed trades, win rate, P&L, expectancy (the mean P&L
per closed trade), average R, profit factor, and the largest win and loss.

## Download

The Trades tab has "Trades CSV": every leg with its trade id, entry, exit,
P&L, R, worst and best move, exit efficiency, exit trigger and your review.
`GET /api/exports/round-trips`.

## Mistakes that keep costing money

When a mistake tag is on 3 or more trades that lost money in the last 30 days, the Journal says so above your trades and results: how many trades, and what they lost together. A trade sold in parts counts once. A trade with no exchange rate is left out and counted. It states what happened and never suggests a trade. `GET /api/journal/mistakes` or `stonks journal mistakes`.

## Screenshots

A review can keep up to 3 chart screenshots, PNG or JPEG, at most 5 MB each. The console refuses another file before it sends it, and the server refuses a bigger one on its declared size, before it reads it. The file type is read from the image itself, never from the browser. Only the portfolio's owner sees them.

## Paper and real money

When a portfolio moves to real money, each trade is labelled with the series its entry day belongs to: `paper` before the move, `live` after. Filter with `series=paper` or `series=live`. Insights also start new P&L and returns on that day and keep the paper history under Earlier results.

## Day notes

One note per trading day: the plan before the session and the review after it. The day is marked on the P&L calendar. Saving both empty removes the note. `GET /api/journal/days`, `PUT /api/journal/days/{day}`.

## Notes from the assistant

Under an assistant answer, More then Save to journal keeps the whole answer as a note on a ticker or one of your playbooks. The note keeps the time of the data the answer used and what its figures were checked against, and links back to the chat. Notes are yours alone and go with your account. Read them under Notes in the journal. `POST /api/assistant/messages/{id}/journal`, `GET /api/journal/notes`, `DELETE /api/journal/notes/{id}`.

## Speed

The service keeps each book's built ledger in memory until a fill, an
order, a broker sync, a CSV import or a corporate action changes it. A
read checks that with one small query, so it never shows a stale ledger.

## The P&L calendar

Each closed leg books its realised P&L on its exit day. Days sum into ISO
weeks (Monday to Sunday) and months. Money is in the portfolio's base
currency. A leg whose currency has no exchange rate is left out and counted.

## Where to find it

- Console: Search (Ctrl K), then Journal (`/journal`). The views are Trades, Calendar, Results, Playbooks, Notes and Costs.
- CLI: `stonks journal trades | show | review | calendar | breakdown | playbooks`.
- API: `/api/journal/*`. Reviews, playbooks and notes need `portfolio.manage` to write.
- MCP: `list_round_trips`, `get_round_trip`, `get_pnl_calendar`,
  `get_journal_breakdown`, `list_playbooks`.
