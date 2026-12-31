# Runbook: broker outage

Use this when the Health page shows an IB Gateway as down, a push says "Broker gateway ... is down", or `stonks health` fails the `broker:<gateway>` check.

```mermaid
flowchart LR
  A[gateway down alert] --> B{container running?}
  B -->|no| C[start or restart it]
  B -->|yes| D{login pending on phone?}
  D -->|yes| E[approve in IBKR Mobile]
  D -->|no| F{competing session?}
  F -->|yes| G[log out the other session]
  F -->|no| H[read gateway logs, restart]
  C & E & G & H --> I[wait for broker_health ok]
  I --> J[resume paused auto books]
```

## What Stonks does on its own

- `broker_health` probes each gateway every 5 minutes and stores the result in `broker_gateway_status`.
- While a gateway is down no order goes out. Tickets that miss their submit window expire. Nothing is ever sent late, and the next tick decides again.
- A gateway down for 2 trading sessions, or with a real fault (login refused, wrong account, competing session), pauses the auto subscriptions of its portfolios.
- When it answers again, a "Broker gateway ... is back" notice goes out. Paused books stay paused until a person resumes them.

The alert opens the same steps in plain words in the console (`/help/runbooks#broker-outage`). This page adds the server commands.

## Steps

1. Look at the gateway container on the server:

   ```bash
   cd /opt/stonks/deploy
   docker compose --profile ibkr-paper ps          # or --profile ibkr-live
   docker compose logs --tail 200 ib-gateway-paper
   ```

2. Container stopped or unhealthy: start it again.

   ```bash
   docker compose --profile ibkr-paper up -d ib-gateway-paper
   ```

3. Container running but not logged in: check your phone. A pending IBKR Mobile approval means the weekly login is waiting. See [gateway-reauth.md](gateway-reauth.md).
4. Logs mention a competing session (code 10197): someone logged in with the gateway's username in TWS, the web portal or the app. Log that session out. The gateway must have its own username. Cancels and **Stop trading** still go out meanwhile. A new order waits until IBKR answers again.
5. Logs mention 1100 (link to IBKR lost): IBKR's side is down. Wait. The gateway reconnects by itself and logs 1101 or 1102.
6. Anything else: restart the gateway once.

   ```bash
   docker compose --profile ibkr-paper restart ib-gateway-paper
   ```

7. Wait for the next `broker_health` run (5 minutes). The Health page, `GET /api/brokers/gateways` or `stonks health` should show it connected.

## After the outage

- Check open orders. An order whose submit timed out is `unknown`, and that portfolio sends nothing until reconciliation finds it. Run `uv run stonks live reconcile --portfolio <id>`. If an order stays unknown, use [stuck-order.md](stuck-order.md).
- Today's tickets: if the submit window has passed, they expired. Do not place them by hand. The next tick decides afresh.
- Resume paused auto books only after the gateway has been healthy for a full check cycle and no order is unknown. Resume from the follow control on Today or on the strategy page. It asks for a fresh second factor.
- An outage longer than a day during the paper soak shows in `stonks live soak-report` as an outage day. Note the cause.

## When Stonks itself is down

For a person with no technical knowledge, use the printed page [When the owner is away](owner-away.md).

Use this when the console says "Can't reach Stonks" and trading must stop now. The console's Stop trading links here when a press cannot reach the server.

1. **Cancel the working orders at the broker.** This needs nothing from Stonks. Do not close positions unless you mean to.

   | Broker | Where |
   |--------|-------|
   | Interactive Brokers | Trader Workstation: Global Cancel (in the Edit or Trade menu, by version). Or in Client Portal or IBKR Mobile: open Orders and cancel each live order. |
   | Alpaca | The dashboard: Orders, select all, Cancel. Check that you are on the right account, paper or live. |
   | eToro | Portfolio, then Orders: cancel each pending order. |

   Menu names change. Look for the list of open orders. It is right when that list is empty.

   An empty list also means no protective stops. If the PC stays off for more than a day, put them back by hand: see [When the PC is off for days](#when-the-pc-is-off-for-days).
2. **Stop Stonks from sending more.** Stonks can be out of reach for you and still run. If you can reach the server, stop the app and the gateway, so nothing new goes out:

   ```bash
   cd /opt/stonks/deploy
   docker compose stop --timeout 10 api scheduler      # only the ones you run
   docker compose --profile ibkr-live stop ib-gateway-live   # or ib-gateway-paper
   ```

   If you cannot reach the server, call the broker's trading desk and ask them to cancel your orders and to block orders from the API. At Alpaca and eToro you can also delete the API key in your account settings.
3. **Look again after a minute.** An order sent just before you stopped the server can show up late. Cancel it too.
4. **Put the stop on record before trading can start.** Start the app with the gateway still stopped, and press Stop trading (or run `uv run stonks halts kill --scope global --reason "stopped at the broker"`). Only then start the gateway. Every portfolio now stays stopped until someone resumes it.
5. Then follow [After the outage](#after-the-outage): reconcile, check unknown orders, and resume only when it is safe.

The Stop trading sheet and the Stop and resume page both link to this part. The link opens on GitHub, so it works while Stonks is down. Keep a copy or a bookmark on your phone.

Stonks never sends an order again on its own after a lost connection. A press that did not reach it changed nothing. The console asks Stonks what became of the press once it can, and says whether it went through.

## When the PC is off for days

Use this before a trip, a repair or a power cut that keeps the PC off for more than a day while a real-money portfolio holds positions. With protective stops on, each position Stonks opened has one good till cancelled stop at the broker. The broker keeps it working while the PC is off. These steps check that, and place a stop by hand where one is missing.

A stop limits how long a loss runs. It does not protect against a gap: a price that opens far below the stop sells at the open price.

### See which positions have a stop

The Portfolios page lists every real-money position with no stop the broker confirmed. Look at it before the PC goes off. At the broker:

- **IBKR Mobile:** open Portfolio for the positions, then Orders. A stop shows as type STP, side SELL for a long (BUY for a short), with time in force GTC.
- **Client Portal (web):** Portfolio, then the Orders panel. Filter on working orders.
- **Trader Workstation:** the Activity or Orders window. Working stops show in the Orders tab.

Each position should have one stop whose quantity is the whole position. Each Stonks order carries an order reference: the Stonks order id, or `stk-` and a code when the id is long. That tells them apart from your own orders.

### Place a stop by hand

1. Open the position and choose Sell (Buy to cover a short).
2. Order type: Stop. Quantity: the whole position.
3. Stop price: the level you accept as the worst exit. Your choice, Stonks gives no advice on it.
4. Time in force: GTC (good till cancelled), so it stays working on the following days.
5. Send it and check it shows as working (Submitted, not Pending).

### When the PC is back

- Stonks books the fills that happened meanwhile, from the broker, before it decides anything (REQ-EXEC-DOWN-5).
- If Stonks was off for at least one full trading session, a real-money portfolio sends its sales but holds new buys. The Portfolios page shows what changed meanwhile. Read it and press **I have read it, buy again** to let new buys go out. `stonks live downtime <portfolio>` shows the same from the shell.
- A stop you placed by hand is your own order. Stonks does not count it as drift and does not cancel it. Cancel it at the broker once Stonks has placed its own stop again, or keep it if you prefer.

### Rehearse it first

Before the first real-money stage, and once a year after, turn the PC off for a full session while a broker paper portfolio holds positions with stops. When it is back, run:

```bash
uv run stonks live rehearsal record <portfolio> --kind downtime
```

It checks that every position kept its stop at the broker and that the books match. The gate to real money asks for a passing one from the last 365 days.
