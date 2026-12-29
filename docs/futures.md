# Futures (research and paper)

Futures can be tested and held on paper. Nothing here sends an order to a broker. Live futures are out of scope (LEAD6).

## A contract

Each dated contract is stored in the lake table `futures_contracts` with its multiplier, price step, currency, trading session, first notice day, last trade day and settlement type, plus the margin the exchange asks per contract (`src/stonks/core/futures.py`, `src/stonks/store/futures.py`). A contract with any of the first seven missing gets no price. A backtest lists it as refused and says what it lacks. A later write never erases a known field with an unknown one.

## A backtest

`stonks.futures.backtest.run_futures_backtest` takes one root's contracts, their daily prices and a signal.

```mermaid
flowchart LR
  P[Contract prices] --> C[Continuous series, built forward]
  C --> S[Signal at the close]
  S --> F[Fill next session on the front contract]
  P --> M[Daily mark into cash]
  M --> R[Roll 3 sessions before the deadline]
  F --> L[Trade costs]
  R --> RC[Roll costs, own line]
```

- The continuous series moves by the return of the contract that was front the session before, so a roll never shows as a jump and no past value is ever changed. A day without a price for that contract loses no move: the series takes the return of the contract that is front instead, or waits for the next day with prices. A test proves that adding later sessions and later contracts changes no past signal.
- Fills, marks and rolls happen on the dated contracts. A signal fills at the next session, never the same one.
- The result keeps trade costs and roll costs on separate lines.

## Sizing

A weight is a share of the book held as full contract value, never as margin (`stonks.futures.sizing`). By default the total stays at or below the book's value. A 20% move against every position at once must leave cash above the exchange's margin, or contracts come off the largest position until it does. A contract whose margin is not known is not opened. While an old contract cannot be closed (no price, or a failed fill), the new one may shrink but not grow, so the two together never pass the book's value.

## A paper book in a portfolio

A simulated portfolio can have one paper futures book. Its paper money is apart from the portfolio's cash and value, and it holds one contract at a time. A real-money portfolio cannot have one.

```bash
uv run stonks futures import-contracts contracts.csv   # symbol, root, multiplier, tick_size, currency, session, first_notice, last_trade, settlement, initial_margin
uv run stonks futures import-prices prices.csv         # symbol, day, close
uv run stonks futures open --portfolio ID --cash 100000
uv run stonks futures hold MESH27 --weight 0.5 --portfolio ID   # a share of the book, 0 closes
uv run stonks futures show --portfolio ID
```

The same steps are under `/api/futures`. Contracts and prices are an operator's job, a book belongs to the owner of its portfolio. No data vendor loads futures prices, so they come from a file. The console has no page for futures yet.

## Rolls on paper

```mermaid
flowchart LR
  J[futures_roll, 50 minutes after the close] --> M[Mark on the day's closes]
  M --> Q{3 sessions or fewer left?}
  Q -- no --> S[Keep]
  Q -- yes --> N[Close, open the next contract]
  N -- not finished or late --> A[Notice to the owner the same day]
```

- A held contract rolls or closes 3 sessions before the earlier of its first notice day and last trade day (`FuturesSettings.roll_sessions`, never fewer than 3). With no next contract it closes.
- A roll that does not finish (no price that day, a failed fill, nothing opened after the close) or that comes late, for example because the computer was off, tells the portfolio's owner the same day. The next run tries the roll again, and sends a notice that could not go out.
- A stop of new positions closes what is due and opens nothing. A full stop leaves the contract held and sends the notice.
- Running the same day twice changes nothing, and a late run of an older day never touches a newer book.
