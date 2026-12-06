<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/banner-dark.svg">
    <img alt="Stonks. Research, test and trade strategies on your own server." src="docs/assets/readme/banner-light.svg" width="100%">
  </picture>
</p>

<p align="center">
  <a href="#get-started"><b>Get started</b></a> ·
  <a href="https://github.com/sleousis/Stonks/wiki">Guides</a> ·
  <a href="docs/without-a-broker.md">Without a broker</a> ·
  <a href="docs/deploy.md">Deploy</a> ·
  <a href="https://sleousis.github.io/Stonks/">API reference</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

<p align="center">
  <a href="https://github.com/sleousis/Stonks/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/sleousis/Stonks?label=release&color=2a3ee0"></a>
  <a href="LICENSE"><img alt="License: all rights reserved" src="https://img.shields.io/badge/license-all%20rights%20reserved-59616e"></a>
</p>

Stonks takes a trading idea from research to a running portfolio in one place. It loads market data into a local lake, tests each strategy against a suite of robustness checks, and runs a daily trading run for your portfolios. A portfolio can send you signals only, trade on paper, wait for your approval on each trade, or trade on its own.

It covers stocks, crypto, commodities and bonds. You use it from the web console, the command line, the REST API or an MCP client, and they all share one service layer.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/today-dark.png">
  <img alt="The Today page of the Stonks console with sample data. A session strip across the top shows the paper portfolio, market hours and the next trading run. Below it are the portfolio value, cash, open orders, paper days and the day's fills tape." src="docs/assets/readme/today-light.png" width="100%">
</picture>

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/flow-dark.svg">
  <img alt="How Stonks works. Data goes into the lake. The Lab tunes and tests a strategy. Strategies that hold up are approved in the registry. The daily trading run builds orders for each portfolio through risk checks. Each portfolio sends alerts, trades on paper with the simulated broker, or trades real money at your broker after the live stage gates. Halts, risk rules and broker reconcile checks sit before every order." src="docs/assets/readme/flow-light.svg" width="100%">
</picture>

A strategy reaches real money only after it holds up in the Lab, runs on trial with paper money and passes the live stage gates. Halts, a kill switch, risk rules and broker reconcile checks sit in front of every order.

## What you get

<table>
<tr>
<td width="50%" valign="top">

**Tests before trust**<br>
Walk-forward, out-of-sample, deflated Sharpe, PBO, permutation and stress tests. Every Lab result says Held up or Did not hold up. [Principles](docs/principles.md)

</td>
<td width="50%" valign="top">

**Signals with no broker**<br>
Test a strategy, follow it in Alerts only and get its signals on Telegram. No broker account needed. [Without a broker](docs/without-a-broker.md)

</td>
</tr>
<tr>
<td valign="top">

**Four ways to follow**<br>
Each portfolio follows a strategy in Alerts only, Paper, Approve each trade or Automatic. Paper and real money always look different. [Accounts and modes](docs/design/accounts-and-modes.md)

</td>
<td valign="top">

**Safety in front of every order**<br>
Risk rules, a kill switch, circuit breakers and broker reconcile checks. Real-money actions ask for a confirmation, and some for a fresh second factor. [Security](docs/security.md)

</td>
</tr>
<tr>
<td valign="top">

**Build without code**<br>
The Strategy Studio turns rules into a strategy you can test and put on trial. Or start from the [strategy catalog](docs/strategies/README.md).

</td>
<td valign="top">

**On your phone**<br>
The console installs as a web app. Check the day, approve tickets or stop trading from your phone, with Web Push alerts. [Console guide](docs/ui.md)

</td>
</tr>
</table>

Also included: a screener and stored universes, factor research, a trade journal, tax reports, CSV statement imports, and an assistant that runs on a model you host and only drafts orders.

## Use it with no broker

You do not need a broker to use Stonks. Out of the box it uses a simulated broker, and Yahoo prices need no key.

1. Load prices, then build a strategy in the Studio or pick one from the catalog.
2. Test it in the Lab.
3. Follow it in Alerts only.
4. Link a Telegram bot. Each trading run sends you the new signals. Nothing trades.

The full walk-through, step by step: [Stonks without a broker](docs/without-a-broker.md).

## A look around

<table>
<tr>
<td width="50%" valign="top">
<img alt="A Lab test of the Momentum strategy on three sample tickers. The verdict reads Did not hold up, with the out-of-sample and period stability tests listed below it." src="docs/assets/readme/lab-result.png"><br>
<b>The Lab.</b> Every test ends in a plain verdict, including when a result does not hold up.
</td>
<td width="50%" valign="top">
<img alt="A starter strategy's page stamped PAPER, with its trial return, worst drop, days on trial and approval check, above the Draft, On trial, Approved and Retired track." src="docs/assets/readme/strategy.png"><br>
<b>Strategies.</b> Each one moves from Draft to On trial to Approved, and shows how far it has come.
</td>
</tr>
<tr>
<td valign="top">
<img alt="The confirmation for a trading run, stamped PAPER, with the simulated broker and the as-of date, and a Start paper run button." src="docs/assets/readme/ticket-paper.png"><br>
<b>Tickets.</b> Confirmations are stamped PAPER or LIVE, so you know which money moves.
</td>
<td valign="top">
<img alt="The Assistant page. Asked how the portfolio is doing this month, it reads the portfolio with a tool step marked Done and replies." src="docs/assets/readme/assistant.png"><br>
<b>The assistant.</b> It uses your tools, as you, and asks before it changes anything.
</td>
</tr>
</table>

<p align="center">
  <img alt="The Today page on a phone, in the light and dark themes side by side." src="docs/assets/readme/phone.png" width="560"><br>
  <sub>Every page works on a phone, in light and dark.</sub>
</p>

## Get started

You need Python 3.12 or newer, [uv](https://docs.astral.sh/uv/), and Node 22 or newer to build the console. You need no paid data key and no broker to try it. Run these from the repo root in a bash shell (Git Bash on Windows):

```bash
uv sync
(cd web && npm ci && npm run build)    # build the console once
cp .env.example .env
echo "STONKS_SECRET_KEYS=$(uv run python -m stonks.security keygen)" >> .env
uv run stonks db init
uv run stonks users bootstrap --email you@example.com
uv run stonks ingest prices --source yahoo --since 2025-01-01 \
  --tickers SPY.US,QQQ.US,IWM.US,EFA.US,EEM.US,TLT.US,IEF.US,GLD.US,VNQ.US,XLE.US
uv run stonks serve
```

- The secret key seals each person's second-factor secret. Without it nobody can sign in with a password.
- `users bootstrap` asks for a password. It also installs the starter set: three simple strategies On trial, and the ten funds above as the trading universe when none is set. `uv run stonks starter install` does the same on its own.
- Open http://127.0.0.1:8000, sign in, and set up your authenticator app.

To keep it running for yourself or for several people:

| Where | What it takes | Guide |
|---|---|---|
| One Windows PC | No Docker. `stonks serve` from a checkout, started by a hidden scheduled task | [Local PC without Docker](docs/deploy.md#local-pc-without-docker) |
| Home server | Docker Compose on a mini PC or your own PC, reached over Tailscale | [Home server guide](docs/deploy.md#local-home-server-guide) |
| Cloud VM | Docker Compose on a rented VM, about 6 to 15 EUR a month | [Cloud VM guide](docs/deploy.md#cloud-vm-guide) |

Server sizes and limits are in [Capacity and cost](docs/capacity.md). For the full EODHD data set, add `EODHD_API_KEY` to `.env` and read [Backfill](docs/backfill.md).

## Accounts and safety

- **Open sign-up.** Anyone who reaches your Stonks can create an account. An admin can require approval for each new account or close sign-up. [Sign-up](docs/signup.md)
- **Roles.** Viewer, trader and admin. Real money stays locked for a new account until an admin allows it.
- **Two-factor.** Every sign-in needs an authenticator app.
- **Stop trading.** It is one click away on every page, and a halt turns the session strip red everywhere.

## Data, brokers and alerts

| | Used for |
|---|---|
| **EODHD** | Prices, fundamentals, news and calendars into the lake. The free tier gives end-of-day prices for one year. |
| **Yahoo** | Prices and profiles, with no key. |
| **SEC EDGAR** | Filings, insider trades and fund holdings. |
| **Simulated broker** | The default. Paper trading with no account. |
| **Interactive Brokers** | Live trading, staged from paper to small live amounts. |
| **eToro** | Through its official API. |
| **DEGIRO** | CSV statement import only. |
| **Alerts** | Web Push, email, Telegram and your own webhook. |

## Documentation

**For traders.** [Guides and glossary](https://github.com/sleousis/Stonks/wiki) · [Without a broker](docs/without-a-broker.md) · [Strategies](docs/strategies/README.md) · [Journal](docs/journal.md) · [Tax](docs/tax.md)

**For operators.** [Deploy](docs/deploy.md) · [Operations](docs/operations.md) · [Capacity and cost](docs/capacity.md) · [Backfill](docs/backfill.md) · [Security](docs/security.md)

**For developers.** [Architecture](docs/architecture.md) · [Principles](docs/principles.md) · [Requirements](docs/requirements/README.md) · [Testing](docs/testing.md) · [API reference](https://sleousis.github.io/Stonks/) · [Roadmap](docs/roadmap.md)

## Contributing

Issues and pull requests are welcome. Tests come first, and the default run makes no network calls: `uv run pytest -n auto`. Read [CONTRIBUTING.md](CONTRIBUTING.md) before you start, and report security issues as [SECURITY.md](SECURITY.md) describes.

## License and disclaimer

The source is published so it can be read. All rights are reserved, and using it needs written permission. See [LICENSE](LICENSE).

Stonks is not financial advice. Trading can lose money. Read [DISCLAIMER.md](DISCLAIMER.md) before you trade with it.
