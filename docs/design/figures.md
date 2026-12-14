# How figures are shown

One set of rules for every number in the console. The code is
`web/src/app/core/format/format.ts`, and tables follow it through a column's
`format`.

## Currency

- Every money figure names its currency. `formatMoney` and money columns,
  chart series and price charts do not compile without one.
- A quote, an order, a fill, a ticket or a cost is in the **instrument's**
  currency. A balance, a profit or a total is in the **portfolio's**.
- A price from the lake keeps the unit the exchange quotes: `GBX` is pence.
  Orders and fills are in the major unit, pounds.
- When the currency is not known, the figure has no symbol. Nothing falls back
  to dollars.
- A table names the currency once in the header when every row shares it, and
  in each cell when they differ.

## Totals over currencies

- A total over portfolios in different currencies is converted, and says to
  which currency and at the rates of which day.
- Amounts that are not converted are never added up. They are shown apart:
  US$120.00 + €40.00.
- Paper and real money are never added together.

## Rounding

Rounding is for display only. Sums, averages and returns are worked out from
the full values and rounded once, at the end. So a column of rounded figures
can differ from its total by the last digit.

| Figure | Shown as | Format |
| --- | --- | --- |
| Money | The currency's minor unit: US$ 2, yen 0, dinar 3 | `money`, `signedMoney` |
| Price per share or coin | The minor unit, and below 1 four figures after the zeros | `price` |
| Percent | 2 places | `percent`, `signedPercent` |
| Quantity | As it was sized: whole lots have no decimals, a fraction up to 4 places, up to 8 below one unit | `quantity` |
| Axis labels and tiles with little room | Shorter (US$12.3K), with the full figure in the readout or the table | `compact` |

The server rounds every order to the instrument's lot before it is stored
(`portfolio/lots.py`), so the console shows the size it was given and never
rounds it to another one.
The short holdings list on Today is the one exception: it rounds to 2 places,
and the Holdings table has the full figure.

A dense view may show percents with 1 place (the monthly returns grid, shares
and win rates). It never shows more places than the value has.

## Sign

- A gain has a plus, a loss has a minus, and zero has neither. Colour repeats
  the sign and never replaces it.
- A table column with `tone` shows the sign by itself for money and percents.
- The green and the red stay apart for people with red-green colour blindness,
  in both themes (`tests/unit/test_gain_loss_colours.py`).

A missing value is an en dash, never a zero.
