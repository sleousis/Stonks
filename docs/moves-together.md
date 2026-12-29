# What moves together

Ten holdings are not ten bets when they rise and fall as one. The page
`/insights/together` shows which holdings move alike, which carry the risk,
how many independent bets that is, and what a basket would change before
you buy it.

```mermaid
flowchart LR
  B[Portfolio, watchlist or typed names] --> R[One reader of daily returns]
  P[(Adjusted closes)] --> R
  X[(Exchange rate of each day)] --> R
  R --> S[Shared days only]
  S --> A[How alike each two are]
  S --> K[Share of the risk]
  F[(Fund lists)] --> C[Risk by company]
  K --> C
  K --> T[A basket, before and after]
```

It says what today's holdings did together on past days. It is not a
forecast and not advice, and nothing is ordered from it.

## What you can read

| Part | What it says |
|---|---|
| Independent bets | How many equal, unrelated holdings would spread risk as well as these do. It is never more than the number of holdings. |
| Money against risk | Each holding's share of the money next to its share of the risk. Cash counts as money without risk. A minus means the holding takes risk away. |
| Acts like one | Names that are 0.6 alike or more on average stand under one line with their sum. |
| How alike they move | A figure from -1 to 1 for each two names, with the range these days allow (95%). On a phone the closest and the least alike pairs take the place of the grid. |
| Inside your funds | The same risk with each fund split into the companies it owns ([look-through](look-through.md)). What the companies with prices here do not explain stays as the rest of the fund. |
| Try a basket | Names and amounts, and the portfolio with and without them over the same days. Each name says which holding it moves most like, and how much of your money is already in it through funds you hold. |

## How the figures are made

- **Days.** You pick 3 months to 5 years, or your own first and last day.
  Every return covers the same days, those on which every name has a price.
  Dividends and splits are in, because the reader takes adjusted closes.
- **Currencies.** A price in another currency is turned into the portfolio's
  currency with the rate of that day. A rate more than a week old converts
  nothing. A name with no stored currency counts as the portfolio's, and the
  page names it.
- **Share of the risk.** The weight of a holding times how much it moves with
  the whole, divided by the whole. The shares sum to 100%.
- **Independent bets.** The average swing of the holdings, by weight, divided
  by the swing of the whole, squared (the diversification ratio).
- **Markets that close hours apart** look less alike by the day than they
  are. The page says so when it applies.

## When there is no figure

A name is left out, with its reason and its share of the money, when:

- it has fewer than 40 days of returns in the period,
- its first price is past the middle of the period,
- its last price is long before the others,
- it trades on other days than the rest,
- Stonks has no price or no ticker for it,
- its currency has no exchange rate, or one on too few of the days. The page
  then names the currency, not the price.

When less than 80% of the invested money can be measured, the page gives no
figure for the whole. A basket with a name nobody can measure gets no
comparison at all, because a risk nobody can measure must not look like none.

## For programs

- `POST /api/insights/together` ([REST](api/rest.md)). It only reads. It is a
  POST because a basket or a typed list does not fit in an address.
- The MCP tool `get_moves_together` gives the assistant the same answer.
- `stonks.portfolio.returns` is the one reader of daily returns. A new figure
  that needs them uses it, so every figure agrees on its days.
