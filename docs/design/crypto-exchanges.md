# Crypto exchanges

How Stonks connects to a crypto exchange, what it checks and what it refuses. Kraken spot is the first one (decision LEAD6). A second one waits until Kraken has run one real portfolio for 30 days (REQ-LEAD-COIN-19).

```mermaid
flowchart LR
  P[Profile module] --> C[Connection] --> K{Key can move money out?}
  K -- yes --> X[Refused, or every new order stops]
  K -- no --> R{Company on the EU list?}
  R -- no --> S[New buys stop, sells go out]
  R -- yes --> B[Shared broker] --> L[Library door] --> E[Exchange]
```

## One module per exchange

A profile (`src/stonks/execution/brokers/crypto/profiles/`) is everything Stonks knows about one exchange:

- the company behind it, its row in the EU register of crypto firms and the day that was checked,
- the names of its key fields and the page where keys are made,
- the endpoints and order fields Stonks may use there,
- how to ask what a key may do.

The connection, the broker, the checks, the API and the console are shared. A new exchange is one new file in that folder. No list anywhere else is edited (REQ-LEAD-COIN-5). A profile with no checked company cannot be registered, so nobody can connect it.

## One door to the library

[CCXT](https://github.com/ccxt/ccxt) (MIT) talks to the exchanges. Only `execution/brokers/crypto/library.py` imports it, and its version is pinned in `pyproject.toml` (REQ-LEAD-COIN-6). Read its changes before you take a newer one. The door adds:

- **An allow-list.** A request to an endpoint the profile does not name is refused before it is signed. No code path can withdraw, transfer, borrow or trade futures.
- **No tags.** The library adds a broker or referral tag to orders at many exchanges. The tags are removed from orders, settings and headers.
- **No secrets in a log.** The library's own logger writes nowhere, its record of the last request is wiped, and an error keeps only a fixed sentence and the exchange's error code.

## What a key may do

| When | What happens |
|---|---|
| You connect | Stonks asks the exchange. A key that can move money out is refused, with the permission to take off and a link. No answer is a refusal too. |
| Before it sends orders | Stonks asks again. |
| Every six hours | The `exchange_checks` job asks for every connection. |
| A key gained that right | Every new order stops and you get a high urgency alert, one a day while it lasts. |
| No answer for a day | New buys stop. Sells still go out. An answer that never came does not clear a stop. |

At Kraken the question is `GetApiKeyInfo`, which needs no permission of its own. Three permissions are refused: withdraw, add a withdrawal address and change one. For an exchange that documents no way to ask, you confirm in writing that withdrawal is off before the first order (REQ-LEAD-COIN-8). Each reading and each confirmation is a row in the state database, and none holds a key.

## The company and the EU register

Each profile names a legal entity and its row in ESMA's register of authorised crypto firms. Kraken's is Payward Europe Solutions Limited in Ireland. Stonks reads the register file again when its last reading is a day old. When the company is gone, or the file cannot be read for a day, new buys there stop and sells stay open (REQ-LEAD-COIN-7). This is a reading of a public file, not legal advice.

## Turn it on

1. An admin adds `kraken` to `[connections].enabled_providers`. It then only reads.
2. You make a key at Kraken for Stonks alone, with every withdrawal permission off and "Query ledger entries" on, and connect it on Broker connections. There you pick the currency coins trade in.
3. Orders stay off until an admin sets `[connections.crypto] trading = true`.

```toml
[connections.crypto]
trading = false                 # place orders through exchange connections
quote_currency = "EUR"          # when a connection names none
register_max_age_hours = 24     # new buys need a reading at most this old
key_check_max_age_hours = 24
```

```bash
uv run python -m stonks.connections check-key CONNECTION
uv run python -m stonks.connections confirm-withdrawal-off CONNECTION --statement "WITHDRAWAL IS OFF"
```

## Prices, sizes and closed markets

- **Steps.** A size is cut down to the exchange's step, never up. A buy limit is rounded down and a sell limit up. An order below the smallest amount or value is dropped before it is sent, with the reason in "Why not" and on the refused order (REQ-LEAD-COIN-11). The numbers are read from the exchange, not from settings.
- **Closed markets.** Before it sends, Stonks asks whether the exchange and the market are open. The answer is used for at most 30 seconds. A market in maintenance, halted, cancel only, post only or limit only takes no order it would refuse, and no answer counts as closed. The ticket stays approved and shows why. The later passes of the same submit window ask again, and after the window it expires with that reason (REQ-LEAD-COIN-10).

## Fees and the ledger

Stonks asks Kraken to take its fee in money. When the exchange takes it in the coin all the same, `fills.quantity` is what the holding changed by, `fills.fee_units` and `fee_coin` are the coins the fee took, and `fills.fee` is their value at the fill price. So `quantity + fee_units` is what the order filled, and the ledger agrees with the exchange to 8 decimals (REQ-LEAD-COIN-12).

A portfolio's exchange also sets the fees of its paper trades, order previews, plans and tests (REQ-LEAD-COIN-1). A portfolio with no exchange chooses one under Coins. With none chosen the highest fee of the planned exchanges applies.

## One currency

You choose the currency when you connect: EUR unless you pick USD, GBP or CHF. It stays for that connection. Stablecoins are not offered. The `coin_currency` risk rule drops a buy priced in anything else, and the broker refuses it too. A coin's own name says what its price is in: `BTC-USDC.CC` is never read as USD or EUR (REQ-LEAD-COIN-13). A paper portfolio chooses under Coins. With nothing chosen there it trades each coin in the currency of its data, as before.

## Coins from outside

Each sync reads deposits, withdrawals, rewards and purchases made with the exchange's own button, and books them as activities. This needs the key permission "Query ledger entries". Without it the sync still works and the connection page says what is missing.

A coin Stonks did not buy is an outside holding, and no strategy sells it. Under Coins you can hand it to the portfolio's strategies and take it back. A withdrawal counts against outside coins first. Only what is then missing leaves the book. Each change is a row in `coin_holding_changes`, which is append only (REQ-LEAD-COIN-17). A shortfall that no withdrawal explains stays a difference for the reconcile check.

## Practice

Kraken has no test account, so `exchange_practice` takes the place of `broker_paper` there (REQ-LEAD-COIN-18). A broker with a test account keeps `broker_paper`. The provider's class says which one it is, so nobody can pick the easier way.

```mermaid
flowchart LR
  A["Read-only<br/>5 clean sessions"] --> B["Practice<br/>20 clean sessions"] --> C["Each order type<br/>checked by the exchange"] --> D["First 10 real orders<br/>at the smallest size"] --> E["Your own sizes"]
```

- **Fills.** `PracticeBroker` (`execution/brokers/practice.py`) reads the exchange's quotes, fees, minimums and steps and fills the order in Stonks. It sends the exchange nothing. A market order fills at the ask or the bid with the taker fee. A limit order that does not cross waits, and fills with the maker fee when a later look finds the price there.
- **Cash.** Practice starts with the amount you set for the portfolio, in the currency traded there. Each new stay at the stage starts a new book.
- **The gate.** Every check of `broker_paper` applies, with the same 20 clean sessions, the drills and the rehearsals.
- **Order types.** Kraken reads one smallest market buy and one smallest limit buy with `validate=true` and places nothing. Both must pass within `order_check_max_age_days` (7). A later refusal takes the place of a pass. Press "Ask the exchange" on the Stage card, or run `stonks live stage check-orders PORTFOLIO`.
- **First real orders.** The `first_real_orders` rule cuts opening orders to the exchange's smallest size until 10 real orders have filled. The broker refuses a larger one from any other path. A sell is never held. No setting turns this off.
- **Two ledgers.** Practice and real fills share the tables. Positions, settled cash, stops, tax and the journal leave practice fills out once the portfolio trades for real (`production/live/practice.py`).

What practice cannot show: how deep the market is, how long an order waits, or that a real order fills. The first real orders are the first proof of that.

Coins bought for real stay at the exchange when you move the portfolio back to practice. Practice does not touch them. Move down to `sim_paper` instead to keep selling them.

## What is not built yet

- The time-off drill needs a stop that waits at the exchange. Resting stops are REQ-LEAD-COIN-14, so until they land the gate to real money cannot pass at Kraken.

- Resting stops and the other open rows are REQ-LEAD-COIN-14 to -16.
- Nothing has run against a real Kraken account. The tests use a local stand-in for its API (`tests/fakes/kraken_server.py`).
