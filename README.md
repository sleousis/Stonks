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

Stonks takes a trading idea from research to a running portfolio in one place. It loads market data into a local lake, tests each strategy against a suite of robustness checks, and runs your portfolios once a day. A portfolio can send you signals only, trade on paper, wait for your approval on each trade, or trade on its own.

It covers stocks, crypto, commodities and bonds. You use it from the web console, the command line, the REST API or an MCP client, and they all share one service layer.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/today-dark.png">
  <img alt="The Today page of the Stonks console with sample data. A session strip across the top shows the Sample data portfolio on paper, market hours and the next trading run. Below it are the portfolio value, cash, open orders, paper days and the day's fills tape." src="docs/assets/readme/today-light.png" width="100%">
</picture>
<p align="center"><sub>Sample data. No real holdings.</sub></p>

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/flow-dark.svg">
  <img alt="How Stonks works, in two rows. Data goes into a local lake, the Lab tunes and tests a strategy, and the registry holds it on trial, approved or retired. Then the daily trading run turns signals into orders, the safety checks (halts, a kill switch, risk rules and broker reconcile checks) look at every order, and the portfolios follow in alerts only, paper, approve each trade or automatic. Where it goes: alerts on Telegram, Web Push or email, paper trades at the simulated broker, and live trades at your broker after the stage gates." src="docs/assets/readme/flow-light.svg" width="100%">
</picture>

Before a strategy trades real money, it goes through the Lab, runs on trial with paper money, and is approved (after a passing go-live check or a recorded override). Then the live stage gates start it small. Halts, a kill switch, risk rules and broker reconcile checks sit in front of every order.

## What you get

- **Tests before trust.** Walk-forward, out-of-sample, deflated Sharpe, PBO, permutation and stress tests. Every Lab result says Held up or Did not hold up. [Principles](docs/principles.md)
- **Signals with no broker.** Test a strategy, put it on trial, follow it in Alerts only and get its signals on Telegram. No broker account needed. [Without a broker](docs/without-a-broker.md)
- **Four ways to follow.** Each portfolio follows a strategy in Alerts only, Paper, Approve each trade or Automatic. Paper and real money always look different. [Accounts and modes](docs/design/accounts-and-modes.md)
- **Safety in front of every order.** Risk rules, a kill switch, circuit breakers and broker reconcile checks. Real-money actions ask for a confirmation, and some for a fresh second factor. [Operations](docs/operations.md) · [Service levels](docs/slo.md) · [Security](docs/security.md)
- **Build without code.** The Strategy Studio turns rules into a strategy you can test and put on trial. Or start from the [strategy catalog](docs/strategies/README.md).
- **On your phone.** The console installs as a web app. Check the day, approve tickets or stop trading from your phone, with Web Push alerts. [Install and notifications](docs/ui.md#install-and-notifications-pwa)

Also included: a screener and stored universes, factor research, a trade journal, tax reports, CSV statement imports, and an assistant that runs on a model you host and only drafts orders.

## Use it with no broker

You do not need a broker to use Stonks. Out of the box it uses a simulated broker, and Yahoo prices need no key.

1. Load prices, then build a strategy in the Studio or pick one from the catalog.
2. Test it in the Lab.
3. Put it on trial: Put on trial on the Studio's Ship tab, or Put it on trial after a Lab test that held up.
4. Follow it in Alerts only, on the strategy's page.
5. Link a Telegram bot. Each trading run sends you the new signals. Nothing trades.

The quick start below already puts three starter strategies on trial, so you can follow one in Alerts only straight away.

The full walk-through, step by step: [Stonks without a broker](docs/without-a-broker.md).

## A look around

<img alt="A Lab test of the Momentum strategy on three sample tickers. The verdict reads Did not hold up, with the robustness tests and their results listed below it." src="docs/assets/readme/lab-result.png" width="100%">

**The Lab.** Every test ends in a plain verdict, including when a result does not hold up.

<img alt="A starter strategy's page, stamped PAPER, with its trial return, worst drop, days on trial and approval check above the Draft, On trial, Approved and Retired track." src="docs/assets/readme/strategy.png" width="100%">

**Strategies.** Each one moves from Draft to On trial to Approved, and shows how far it has come.

<img alt="The confirmation for a trading run, stamped PAPER, with the simulated broker, the as-of date and a Start paper run button." src="docs/assets/readme/ticket-paper.png" width="100%">

**Tickets.** Confirmations are stamped PAPER or LIVE, so you know which money moves.

<img alt="The Assistant answering how the portfolio is doing this month. A tool step that reads the portfolio is marked Done, and the reply gives the sample portfolio's value, its positions and its cash." src="docs/assets/readme/assistant.png" width="100%">

**The assistant.** It uses your tools, as you, on a model you host. It runs research on its own and asks before any other change. It can draft an order but never places one.

<p align="center">
  <img alt="The Today page on a phone, in the light and dark themes side by side." src="docs/assets/readme/phone.png" width="520"><br>
  <sub>Every page works on a phone, in light and dark.</sub>
</p>

## Get started

You need Git, Python 3.12 or newer, [uv](https://docs.astral.sh/uv/), and Node 22 or newer to build the console. You need no paid data key and no broker to try it. Run these in a bash shell. On Windows, use Git Bash inside Windows Terminal, because the password prompt needs a real console.

Running Stonks needs written permission from the copyright holder. See [LICENSE](LICENSE).

```bash
git clone https://github.com/sleousis/Stonks.git
cd Stonks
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

- **One Windows PC.** No Docker. `stonks serve` runs from a checkout, started by a hidden scheduled task. [Local PC without Docker](docs/deploy.md#local-pc-without-docker)
- **Home server.** Docker Compose on a mini PC or your own PC, reached over Tailscale. [Home server guide](docs/deploy.md#local-home-server-guide)
- **Cloud VM.** Docker Compose on a rented VM, about 6 to 15 EUR a month. [Cloud VM guide](docs/deploy.md#cloud-vm-guide)

Server sizes and limits are in [Capacity and cost](docs/capacity.md). For the full EODHD data set, add `EODHD_API_KEY` to `.env` and read [Backfill](docs/backfill.md).

## Accounts and safety

- **Open sign-up.** Anyone who reaches your Stonks can create an account. An admin can require approval for each new account or close sign-up. [Sign-up](docs/signup.md)
- **Roles.** Viewer, trader and admin. Real money is each trader's own responsibility: it opens once they pass the checks in [Sign-up](docs/signup.md), with no admin step.
- **Two-factor.** Every sign-in needs an authenticator app.
- **Stop trading.** Stop trading sits in the session strip on every page once you have something to stop. A kill switch turns the strip red, other halts turn it amber.

## Data, brokers and alerts

| | Used for |
|---|---|
| **EODHD** | Prices, fundamentals, news and calendars into the lake. The free tier gives end-of-day prices for one year. |
| **Yahoo** | Prices and profiles, with no key. |
| **SEC EDGAR** | Filings, insider trades and fund holdings. |
| **Simulated broker** | The default. Paper trading with no account. |
| **Interactive Brokers** | Live trading, staged from paper to small live amounts. |
| **eToro** | Through its official API. |
| **Kraken** | Reads coins and cash with a key that cannot withdraw. No real buys yet. |
| **DEGIRO** | CSV statement import only. |
| **Alerts** | Web Push, email, Telegram and your own webhook. |

## Documentation

**For traders.** [Guides and glossary](https://github.com/sleousis/Stonks/wiki) · [Accessibility](https://sleousis.github.io/Stonks/accessibility.html) · [Without a broker](docs/without-a-broker.md) · [Strategies](docs/strategies/README.md) · [TradingView scripts](docs/tradingview.md) · [Journal](docs/journal.md) · [Tax](docs/tax.md)

**For operators.** [Deploy](docs/deploy.md) · [Operations](docs/operations.md) · [Capacity and cost](docs/capacity.md) · [Backfill](docs/backfill.md) · [Security](docs/security.md)

**For developers.** [Architecture](docs/architecture.md) · [Principles](docs/principles.md) · [Requirements](docs/requirements/README.md) · [Testing](docs/testing.md) · [API reference](https://sleousis.github.io/Stonks/) · [Roadmap](docs/roadmap.md)

## Contributing

Issues and pull requests are welcome. Tests come first, and the default run makes no network calls: `uv run pytest -n auto`. Read [CONTRIBUTING.md](CONTRIBUTING.md) before you start, and report security issues as [SECURITY.md](SECURITY.md) describes.

## License and disclaimer

All rights are reserved. The source is published so it can be read, and nothing more. You may not use, copy, change, merge, publish, share, sublicense or sell any part of it, as source or built, without written permission from the copyright holder. Third-party code in this repository keeps its own license, named in the module that holds it. The software comes as is, with no warranty of any kind, and the author is not liable for any claim or damage from it. [LICENSE](LICENSE) is the binding text.

Stonks is not financial advice. Trading can lose money. Read [DISCLAIMER.md](DISCLAIMER.md) before you trade with it.
