# IB Gateway

Stonks trades at Interactive Brokers through IB Gateway, a small Java app that holds the login session. It runs as a container next to the api. Design: [docs/design/live-trading.md](../../docs/design/live-trading.md), section 3.

## The two services

| Service | Profile | Account | Port on the `ibkr` network |
|---------|---------|---------|----------------------------|
| `ib-gateway-paper` | `ibkr-paper` | IBKR paper account | 4004 |
| `ib-gateway-live` | `ibkr-live` | IBKR live account | 4003 |

- Image `ghcr.io/gnzsnz/ib-gateway` (IB Gateway plus IBC, which types the login and restarts the app). It is pinned by version tag and digest in `deploy/compose.yaml`. Update it on purpose and test on paper first.
- Ports 4004 and 4003 are the image's relays to the gateway's API port. They live on the `ibkr` network, which is internal: only `api`, `scheduler` and the gateways join it. Nothing is published on the host.
- The gateways reach IBKR's servers through their own `ibkr_egress` network. No Stonks service joins it.
- VNC is off. See [One-off manual login](#one-off-manual-login-over-vnc) to turn it on for a moment.
- Each gateway has a 1 GB memory limit (`IBKR_GATEWAY_MEMORY`).

```mermaid
flowchart LR
  subgraph ibkr["ibkr network (internal)"]
    API[api<br/>tick, submit, sync]
    SCH[scheduler<br/>broker_health]
    GP[ib-gateway-paper :4004]
    GL[ib-gateway-live :4003]
  end
  API --> GP
  API --> GL
  SCH -. probe .-> GP
  SCH -. probe .-> GL
  GP -- ibkr_egress --> IB[(IBKR servers)]
  GL -- ibkr_egress --> IB
  PHONE[IBKR Mobile] -. weekly 2FA .-> IB
```

## Secret files

The username and password come only from files in `deploy/ibkr/secrets/`. Docker mounts them into the gateway container at `/run/secrets/`. The Stonks containers never see them. Paper and live have separate files.

| File | Holds |
|------|-------|
| `paper_username.txt` | Paper account username |
| `paper_password.txt` | Paper account password |
| `live_username.txt` | Dedicated live API username |
| `live_password.txt` | Its password |

Create them on the server, in `/opt/stonks/deploy` (or your checkout's `deploy/` folder):

```bash
cd deploy/ibkr/secrets
umask 077
read -r -p 'IBKR paper username: ' u && printf '%s' "$u" > paper_username.txt
read -r -s -p 'IBKR paper password: ' p && printf '%s' "$p" > paper_password.txt && echo
chmod 600 ./*.txt
# The gateway runs as uid 1000 and Compose mounts the files as they are.
sudo chown 1000:1000 ./*.txt
```

Do the same for `live_username.txt` and `live_password.txt` before you start the live profile.

- `read -s` keeps the password out of your shell history and off the screen.
- Never commit these files. The folder's `.gitignore` ignores everything except itself and its README.
- Never put them in `.env`, TOML, chat or a ticket.
- The image has `TWS_PASSWORD_FILE` but no file variable for the username. The Compose entrypoint reads the username file into `TWS_USERID` inside the container, then starts the image as usual.
- Start a profile only after its two files exist.

To change a password: update the file, then `docker compose --profile ibkr-live up -d --force-recreate ib-gateway-live`.

## A dedicated username

A login with the same username anywhere else (TWS, the web portal, the mobile app) kicks the gateway off. IBKR calls this a competing session. So:

- In IBKR's Client Portal, create a **secondary username** with trading rights and market data. The gateway uses it and nothing else does.
- Keep your main username for your own logins.
- Never run the paper and live gateways with the same username. Each login would end the other.

## The weekly login

- **Daily.** IB Gateway must restart once a day. IBC restarts it at `AUTO_RESTART_TIME` (`IBKR_AUTO_RESTART_TIME`, default `11:45 PM` in `IBKR_TIME_ZONE`, default `America/New_York`). This keeps the session, so no 2FA is needed. Pick a quiet time away from the submit window (open minus 20 minutes) and the tick (close plus 45 minutes).
- **Weekly.** After IBKR's Sunday reset (about 01:00 US Eastern) the session expires. IBC types the password and IBKR pushes an approval to **IBKR Mobile** on your phone. Approve it.
- **Missed it?** `TWOFA_TIMEOUT_ACTION=restart` and `RELOGIN_AFTER_TWOFA_TIMEOUT=yes` make the gateway restart and ask again, so a late approval still works.
- Stonks sends a push every Sunday evening (`ibkr_reauth_reminder`) and checks the gateway every 5 minutes (`broker_health`). The check logs in with the health client id, reads the managed account and the server time. A wrong account, a login that did not finish or a competing session pauses auto at once.

If the gateway is down at submit time, no orders go out that day and the tickets expire. Nothing is ever sent late. Down for two sessions in a row pauses auto subscriptions. See the design doc, "When the gateway is down".

## One-off manual login over VNC

Sometimes IBKR asks for something IBC cannot type (a new agreement, a security question). Turn VNC on for a few minutes, over Tailscale only:

1. Create `deploy/ibkr/secrets/vnc_password.txt` (as above, `chmod 600`, owner 1000).
2. Add a file `deploy/compose.vnc.yaml` on the server only:

   ```yaml
   services:
     ib-gateway-live:
       environment:
         VNC_SERVER_PASSWORD_FILE: /run/secrets/ibkr_vnc_password
       secrets: [ibkr_live_username, ibkr_live_password, ibkr_vnc_password]
       ports: ["${STONKS_TS_IP}:5900:5900"]
   secrets:
     ibkr_vnc_password:
       file: ./ibkr/secrets/vnc_password.txt
   ```

   `STONKS_TS_IP` is the server's Tailscale address (`tailscale ip -4`). Binding to it keeps the port off the public internet and off your home network.
3. `docker compose -f compose.yaml -f compose.vnc.yaml --profile ibkr-live up -d ib-gateway-live`
4. Connect a VNC viewer from a tailnet device to `<server>:5900`, finish the login.
5. Turn it off again: `docker compose --profile ibkr-live up -d ib-gateway-live`, then delete `vnc_password.txt` and `compose.vnc.yaml`.

## Memory

The gateway is a Java process. Plan about 1 GB per gateway.

- A 4 GB VM or home server holds the core stack plus one gateway.
- Paper and live at once want 8 GB.
- See [docs/capacity.md](../../docs/capacity.md).

## How Stonks connects

In your server config (TOML), one table per gateway:

```toml
[brokers.ibkr]
allow_live = false          # the live gateway is refused until you set true

[brokers.ibkr.gateways.paper]
host = "ib-gateway-paper"
port = 4004
mode = "paper"
portfolios = ["pf_default"]

[brokers.ibkr.gateways.live]
host = "ib-gateway-live"
port = 4003
mode = "live"
portfolios = ["pf_live"]
account_id = "U1234567"     # the expected account, not a secret

[brokers.ibkr.orders]
default_time_in_force = "opg"   # join the opening auction
collar_bps = 100                # a market order goes out as a limit this far through the reference
order_ref_max_length = 40       # longer client ids go out as a stable hash
```

- `host` is the Compose service name. It resolves only on the `ibkr` network.
- `portfolios` lists the portfolio ids that trade through that gateway.
- `allow_live = false` is the default. Keep it until the paper gate in the design doc passes.
- `account_id` is checked on every connect. A paper gateway must be logged in to a `DU` account and a live one to a `U` account, or Stonks refuses to trade.
- `[brokers.ibkr.health] probe = "socket"` only checks the port, for a gateway that is not logged in yet. The default `login` checks the account.
- Contracts are looked up once and cached in the `broker_contracts` table for 7 days (`contract_max_age_days`).
- No username, password or token goes in TOML. The optional Flex statements token is `STONKS_IBKR_FLEX_TOKEN` in `deploy/.env`.
- `account_type = "cash"` is the default and trades long only. Set `"margin"` on a gateway only for a margin account. Its short sales are then checked against IBKR's locate first.

## Client ids and the master client

Each Stonks process talks to the gateway under its own API client id. IBKR lets one session hold a client id at a time, so the API can act while a tick runs.

| Role | Client id | What it does |
|------|-----------|--------------|
| tick | 11 | places the tick's orders (the master) |
| sync | 12 | reads cash, positions and executions |
| health | 13 | the login probe, read only |
| reconcile | 14 | the reconciliation checks |
| stream | 15 | live prices, read only |
| api | 16 | the kill switch and manual orders |

Change them under `[brokers.ibkr.client_ids]`. They must all differ.

IBKR keeps each client in sync with its own orders only. The master client sees every order. Set it once, in each gateway:

1. Open the gateway over VNC (see [One-off manual login](#one-off-manual-login-over-vnc)).
2. In IB Gateway, go to Configure, Settings, API, Settings.
3. Set **Master API client ID** to `11` (the tick's id) and press OK.
4. The setting is stored inside the container. It survives the daily restart, but a recreated container (an image update, `--force-recreate`) loses it. Set it again then.

Without it Stonks still works, only a bit slower: the tick asks every client (`reqAllOpenOrders`) for an order it did not send, such as a manual order.

If you pick another master, tell Stonks in TOML:

```toml
[brokers.ibkr]
master_client_id = 11   # the default: the tick's id
```

The other clients read every open order with IBKR's `reqAllOpenOrders`, so the API still sees the tick's orders.

IBKR lets only the client that placed an order cancel it. So from the API:

- A manual order (client 16) is cancelled at once.
- A tick's order is cancelled in a short session as client 11, when no tick is running.
- While a tick runs, a stop-all kill switch that covers every portfolio of the gateway cancels every order with IBKR's global cancel. That includes orders you placed by hand in TWS. A buys-only kill never does this. Press it again once the tick is done.

## Link a portfolio (the ibkr connection)

A trader links a broker portfolio to a gateway through a connection. The connection holds only the gateway's name, never a login.

1. An admin adds `ibkr` to `[connections] enabled_providers` (or `STONKS_CONNECTIONS_ENABLED_PROVIDERS`).
2. The trader connects provider `ibkr` with the field `gateway` set to a gateway name, for example `paper`.
3. Stonks checks the account the gateway is logged in to and links a broker portfolio to it.

The sync reads cash, positions and the day's executions every few minutes (API client id 12). An auto book trades through the same gateway (client id 11). Manual orders from the web app use client id 16. The account can also hold your own trades. Stonks only trades what it opened, and your holdings stay external.

## Another person's IBKR login

Owner decision EXEC3 (REQ-EXEC-CONN-10): each person who brings their own IBKR login gets their own gateway container. One login is never shared, and one person's gateway never serves another person's portfolio.

| Service | Profile | Secret files |
|---------|---------|--------------|
| `ib-gateway-2-paper` | `ibkr-2-paper` | `2_paper_username.txt`, `2_paper_password.txt` |
| `ib-gateway-2-live` | `ibkr-2-live` | `2_live_username.txt`, `2_live_password.txt` |

### The person takes it in the console

1. You prepare a spare gateway once, with no name on it:

   ```toml
   [brokers.ibkr.gateways.login2_paper]
   host = "ib-gateway-2-paper"
   port = 4004
   mode = "paper"
   claimable = true
   ```

2. The person opens Broker connections, takes the gateway under "Your own Interactive Brokers login" and enters their IBKR account number. From then on it serves only them. Stonks never asks for the login there.
3. The person creates their own secondary IBKR username (see [A dedicated username](#a-dedicated-username)) and types it at the server's terminal. Nothing is shown or logged:

   ```bash
   bash deploy/scripts/ibkr-login.sh 2 paper
   cd deploy && docker compose --profile ibkr-2-paper up -d --force-recreate ib-gateway-2-paper
   ```

4. They approve the login on their phone, then connect Interactive Brokers in the console and pick the gateway. Stonks refuses it when it is logged in to another account than the one they entered.

When the person gives the gateway up, or deletes their account, nobody can take it again: the container may still hold their login. Clear it with `bash deploy/scripts/ibkr-login.sh 2 paper --clear`, remove the container as the script says, and offer it again under a new name in TOML.

### Or the admin sets it up by hand

1. That person creates their own secondary IBKR username and types it with the same script.
2. Add the gateway to TOML and name its owner by Stonks user id (`stonks users list`). Never an email:

```toml
[brokers.ibkr.gateways.login2_live]
host = "ib-gateway-2-live"
port = 4003
mode = "live"
owner = "usr_..."        # their Stonks user id
portfolios = ["pf_..."]  # only their portfolios
account_id = "U..."      # their account, not a secret
```

3. Start the profile. The weekly 2FA approval goes to that person's phone, not yours.

A gateway with an `owner`, taken in the console or named in TOML, refuses every other person: they do not see it, cannot connect or sync through it, and it never serves a portfolio that person does not own. The client ids stay per role (`[brokers.ibkr.client_ids]`): each gateway is its own IBKR session, so the same ids never collide. For a third login, copy the pair in `deploy/compose.yaml` with the next number.

## Order precautions stay bypassed

Owner decision EXEC6 (REQ-EXEC-SAFE-12). In IBKR's API settings, keep **Bypass Order Precautions for API Orders** on. Without it IBKR shows a warning dialog for some orders, and a headless gateway waits on it forever.

Stonks' own caps are the first guard: the risk rules, the fat-finger check, the runaway ceiling, the daily loss limit and the stage caps. As a second guard, set IBKR's account-level precautionary limits at or below Stonks' caps, and write the values down in the deploy checklist:

| IBKR precautionary setting | Set it to | Record it |
|---|---|---|
| Total value limit per order | no more than the book's largest allowed order (the fat-finger check, 10% of equity) | in the deploy checklist |
| Size limit per order (shares) | no more than that order's shares at today's prices | in the deploy checklist |
| Price percentage cap | no tighter than the collar, `[brokers.ibkr.orders] collar_bps` (1%), or IBKR rejects collared orders | in the deploy checklist |

## The first live account: IBKR Ireland in EUR

Owner decision EXEC7 (REQ-EXEC-SAFE-16). The first live account is held by Interactive Brokers Ireland (an EU entity) with EUR as its base currency. Set its account profile in the console (Going live, Account profile) to:

| Field | Value |
|---|---|
| Jurisdiction | `eu` |
| Base currency | `EUR` |
| Account type | `cash` |
| Client class | `retail` |
| FX policy | `convert` (each US stock buy converts EUR to USD for that trade) |

How a US stock buy is funded:

```mermaid
flowchart LR
  T[Tick writes the ticket] -->|fx_funding note: amount and cost| A[You approve]
  A --> S[Submit window]
  S --> C{USD held covers it?}
  C -- yes --> B[Send the buy]
  C -- no --> F[Market order on EUR.USD at IDEALPRO]
  F -->|filled| B
  F -->|not filled| R[Cancel it, refuse the buy]
```

- **On the ticket.** The `fx_funding` account rule adds a line such as "converts about 909.00 EUR to 1,010.00 USD before the buy (1 USD = 0.9000 EUR); estimated cost 2.09 EUR". The rate is the lake's FX rate. A buy the EUR cash cannot pay for, conversion included, is clipped. With no rate, only the USD held is spent.
- **At the broker.** Right before the buy, the IBKR adapter spends the USD held first, then converts the rest plus a 1% buffer for the open (`[brokers.ibkr.orders.fx_conversion]`: `buffer`, `fill_wait_seconds`). It sizes the order at IBKR's own EUR.USD quote and rounds up to a whole euro. The order reference is the buy's plus `/fx`, so a resent buy never converts twice. If the conversion does not fill within `fill_wait_seconds` (20), it is cancelled and the buy is refused. A buy never goes out without its money.
- **Records.** Each conversion is an `audit_log` row (`broker.fx_conversion`) with the pair, amount, rate, estimated cost and outcome. Like orders and fills, it is never deleted. Conversions stay out of the stock ledger: currency positions, orders and executions are not holdings. IBKR's statements hold the exact amounts.
- **Costs.** The ticket estimate uses `[production.risk.rules.account_rules.fx_conversion]`: IBKR's published 0.2 basis points with a minimum of 2, plus a 1 basis point spread. Change both blocks together if IBKR's prices change.

See [docs/design/live-trading.md](../../docs/design/live-trading.md) section 7.

## Orders at the opening auction

Owner decision EXEC1 (REQ-EXEC-BRK-19). The daily tick's orders go to IBKR as opening-auction orders (`OPG`, a limit-on-open with the collar), the fill the backtest assumes. `[brokers.ibkr.orders] default_time_in_force = "opg"` sets it.

IBKR's paper account does not always take auction orders. When the paper gateway refuses one for its time in force, Stonks sends it again as a day order and writes an audit row (`broker.auction_fallback`). The `live_small` gate report then says that paper could not prove the auction path. It does not block. A live gateway never falls back. Turn the fallback off with `paper_auction_fallback = false`.

## The read-only gateway stage

Owner decision EXEC4 (REQ-EXEC-STAGE-14). A portfolio moves `sim_paper`, then `gateway_readonly`, then `broker_paper`. At `gateway_readonly` the gateway is connected and the sync, the reconcile checks and the preview run against it, but no order is sent, not even a close. Moving on to `broker_paper` needs its own gate report: `[production.live.stages] min_gateway_readonly_sessions` sessions (5), each one reconciled and clean, and no order sent.

## Optional Flex statements

A Flex statement adds older trades, dividends, interest, fees and cash moves to the sync.

1. In Client Portal, create an Activity Flex Query (Trades at execution level, and Cash Transactions) and turn on the Flex Web Service. Note the query id and the token.
2. Put the token in `deploy/.env` as `STONKS_IBKR_FLEX_TOKEN`. Never in TOML.
3. Put the query id in TOML:

```toml
[brokers.ibkr.flex]
query_id = "123456"
refresh_hours = 6   # a sync reuses a statement this recent
```

A Flex failure never fails a sync. It is logged and the sync goes on.

## Borrow rates

`stonks ingest borrow` reads IBKR's public short stock files into the lake table `borrow_rates`. It uses IBKR's shared public FTP login, not yours. Pick the markets with `--markets usa,uk` or `[sources.ibkr_borrow] markets`.

## Start and stop

```bash
docker compose --profile ibkr-paper up -d        # paper gateway
docker compose --profile ibkr-live up -d         # live gateway
docker compose logs -f ib-gateway-paper          # watch the login
docker compose --profile ibkr-paper stop ib-gateway-paper
```

Or add `ibkr-paper` (and later `ibkr-live`) to `COMPOSE_PROFILES` in `deploy/.env` so every `up` and deploy starts it.
