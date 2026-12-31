# Stonks without a broker

You can use Stonks with no broker at all. No IB Gateway, no broker connection and no broker account. Out of the box the broker is the simulated one, and no connection provider is turned on.

This page walks through one journey that always works that way: build a strategy, test it, turn it on and get its new signals on Telegram. Nothing trades. `tests/integration/test_no_broker_signal_path.py` and `tests/e2e/test_journeys_no_broker.py` check this journey on every change.

## What works without a broker

| Works | Needs a broker |
|---|---|
| Price data from Yahoo, the lake, charts and the screener | Real-money portfolios (the Real money stages) |
| The Strategy Studio and the Lab | Approve each trade and Automatic follows at a broker |
| On trial strategies and their test books | Broker paper accounts and broker sync |
| Approving a strategy | Reconciliation, the IB Gateway jobs and Going live |
| Alerts only and Paper follows on a Simulated portfolio | |
| Trading runs, the feed, Web Push, email and Telegram | |

The broker jobs of the scheduler (`broker_health`, the IB Gateway checks, `live_submit`, `ingest_borrow` and the rest) skip when there is no gateway, and none of them ever halts trading because a broker is missing.

## The journey

```mermaid
flowchart LR
  D[Yahoo prices] --> S[Studio draft or catalog strategy]
  S --> L[Test it in the Lab]
  L --> T[Put it on trial]
  T --> A[Approve, optional]
  T --> F[Follow in Alerts only]
  A --> F
  F --> R[Trading run]
  R --> N[Signal on Telegram]
```

### 1. Install and load prices

Follow [Get started](../README.md#get-started) in the README. It clones the repo, builds the console, sets the secret key that sign-in needs, creates the first admin and loads Yahoo prices. In short:

```bash
git clone https://github.com/sleousis/Stonks.git
cd Stonks
uv sync
(cd web && npm ci && npm run build)
cp .env.example .env
echo "STONKS_SECRET_KEYS=$(uv run python -m stonks.security keygen)" >> .env
uv run stonks db init
uv run stonks users bootstrap --email you@example.com
uv run stonks ingest prices --source yahoo --since 2025-01-01   --tickers SPY.US,QQQ.US,IWM.US,EFA.US,EEM.US,TLT.US,IEF.US,GLD.US,VNQ.US,XLE.US
uv run stonks serve
```

Then open http://127.0.0.1:8000, sign in and set up your authenticator app.

Yahoo needs no key. Prices are enough. A trading run skips a ticker whose asset class it does not know, so each price update records a small profile for a ticker that has none: the ticker, its exchange and currency from the suffix (`.US` is USD), and its asset class (crypto for a pair like `BTC-USD.CC`, otherwise equity). London tickers (`.LSE`) get no currency, because their lines quote in pence, pounds or dollars. Run `stonks ingest metadata` for them before you trade them. The update never changes a profile that exists. The scheduled price update and the Lab's on-demand fetch do the same.

`uv run stonks ingest metadata --source yahoo --tickers ...` is optional. It adds the name, the sector and the rest. After that the scheduler keeps both fresh: its daily price update reads Yahoo while no `EODHD_API_KEY` is set, and its metadata update reads Yahoo too, unless you set a paid EODHD plan.

Set the tickers the trading run looks at in `[production] universe`, or in the console under Settings. `stonks users bootstrap` sets ten liquid funds when none is set.

### 2. Make a strategy

Either way works:

- **Studio.** Open **Build a strategy** in the menu (or **New strategy** on Strategies). Pick a starting point, a template such as Ride the trend or Blank rules, type a draft name and click Create draft. The draft has three tabs: Build, Test and Ship.
- **Catalog.** Pick one of the ready strategies in the Lab, or open **Strategies** and pick an Approved one.

### 3. Test it in the Lab

Open the Lab. The Test a strategy tab opens in Simple mode: pick a strategy, the tickers to test (tickers you type, a watchlist or a universe) and a start and end date, then click Test it. It runs the Standard robustness tests and puts nothing on trial. The result starts with Held up or Did not hold up. From the shell:

```bash
uv run stonks lab run momentum --tickers SPY.US,QQQ.US,AAPL.US --start 2024-06-01 --end 2025-09-01
```

A Studio draft has its own backtest on its Test tab.

### 4. Put it on trial

A strategy On trial runs its own test book every trading run with simulated money. Its signals are real signals.

- Studio: Put on trial, on the Ship tab of the draft. A trader may do this for their own draft.
- Lab: after a test that held up, click Put it on trial. It needs no new run. If you left out why it should work or what could go wrong, the Lab asks you to fill them in and run it again first.
- Shell: `stonks lab run ... --register` puts it on trial when every robustness test passes.

### 5. What "turn it on" means when you only want alerts

For a person who only wants alerts, turning a strategy on means **following it in Alerts only**. That works for an On trial strategy and for an Approved one. The alerts of an On trial strategy say "(on trial)".

Approving is optional. You may still want it, for example so it trades for the people who follow it on Paper. Approving needs a passing approval check. A new strategy has no trial days yet, so you approve it with an override and a reason of at least 20 characters. Any trader may, and it starts nobody else's trading:

- Console: on the strategy's page click Override…, give the reason, type override and click Override and approve. Every strategy on trial is listed under Strategies, To review.
- Shell: `uv run stonks registry promote STRATEGY_ID --override --reason "Alerts only for me, nothing trades it."`

The override and its reason are kept in the strategy's history.

Approving also makes your default portfolio follow the strategy in Paper. That trades simulated money, never a broker. If you want nothing to trade at all, switch that follow to Alerts only in the next step.

### 6. Follow it in Alerts only

On the strategy's page, in the Follow panel, choose Alerts only and click Follow. Alerts only needs no portfolio. When your portfolio already follows it (after an approval), the panel shows that follow instead: pick Alerts only there. The panel asks first, because your paper days start again from 0. You can also follow from Get set up (in the menu under your name), or switch the mode under My strategies on Today.

Today then shows the strategy under My strategies with "You get its signals. Nothing trades."

Alerts only places no order and writes no fill. You get the signals and nothing else.

### 7. Link Telegram

1. Make a bot with @BotFather in Telegram and copy its token.
2. Put it in `.env` as `STONKS_TELEGRAM_BOT_TOKEN`. Every process that sends or queues alerts reads `.env`, so one line covers them all.
3. So the bot can read your link message, set `[telegram] enabled = true` and restart `stonks serve`. Or run `uv run stonks telegram poll` in a second terminal.
4. In the console open Notifications, Alert settings, Telegram and click Get a link code. From the shell: `uv run stonks telegram link-code --user you@example.com`.
5. On the phone, tap Open Telegram, then Start: the code goes along. Or send `/link CODE` to your bot in a private chat. The code works for 10 minutes. The page shows the link when you come back to it, or run `uv run stonks telegram status --user you@example.com`.

Linking needs no broker. A linked chat also counts as alerts on in Get set up.

### 8. Choose Telegram only for signals

In Alert settings, the grid Which alerts go where has one row per kind of alert and one column per channel that is set up. Telegram gets its column once linked. Email and Webhook get theirs only after you add them under More channels. In the Signals row, untick Push and keep Telegram ticked. Each box saves at once. Send a test notification checks that alerts reach you.

The in-app feed always keeps a copy. Quiet hours are set on the same page. During quiet hours your signals wait, then arrive as one summary message when the quiet hours end.

### 9. Run it every trading day

A trading run scores the strategy and moves its test book. Each new signal (a buy, a sale, an add or a trim of the test book) goes to its Alerts only followers, at most three per strategy and run. A test book fills at the next open, so the alert comes the evening the strategy decides. A second run on the same day sends nothing twice.

The notifications go out through the delivery worker. `uv run stonks serve` runs it by default, so the alerts go out as soon as a run queues them. A scheduler runs it too, and then serve leaves it to the scheduler. A notification is never sent twice. Pick one of these for the daily runs:

- **One process.** Set `[scheduler] backend = "in_process"` and run `uv run stonks serve`. It runs the daily jobs (prices, metadata, the trading run 45 minutes after the close) and delivers the alerts.
- **Two processes.** Run `uv run stonks serve` and `uv run stonks schedule run`.
- **No scheduler.** Run `uv run stonks serve`, and `uv run stonks ingest prices --source yahoo ...` and `uv run stonks tick` from cron after the close. Without serve, also run `uv run python -m stonks.notify deliver` every minute.

`[notify] deliver_in_serve` sets this: `auto` (the default), `on` or `off`.

You can also start a run by hand in the console (admins): Orders, See trading runs, then under Start a trading run untick Dry run and click Start paper run. A dry run sends no alerts.

After each run, read the signals on Today under Today's signals and runs, in Notifications (the bell) or in Telegram.

## Without a bot token

With `STONKS_TELEGRAM_BOT_TOKEN` unset everything above still works. Telegram is simply not offered: Alert settings shows no Telegram column, the Telegram card says the server has no Telegram bot yet, and a link code is refused. Signals still reach the feed, and Web Push or email as your alert settings say.

## See also

- [Operations](operations.md): the scheduler, Telegram and alerts in full.
- [Accounts and modes](design/accounts-and-modes.md): follow modes and portfolios.
- [Vocabulary](design/vocabulary.md): On trial, Approved, Alerts only and the other words.
