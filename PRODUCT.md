# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Anyone who reaches the platform can create an account. A new account starts as a viewer with paper money (the least privilege, see REQ-ACCT-REG-4 in [the requirements](docs/requirements/README.md)); live trading needs the trader role, which an admin grants. An admin can also require approval for each new account, close sign-up, or add people directly. There is no billing. Roles are viewer, trader and admin, and every sign-in needs two-factor authentication. People use the console on desktop and often on a phone, to check the day, approve tickets or stop trading.

## Product Purpose

Stonks takes a trading idea from research to live money in one place. People ingest market data into a lake, test strategies in the lab against a survival suite, promote the survivors, and watch a daily production tick trade one or more portfolios. Each portfolio follows strategies in one of four modes: notify (signal alerts only), paper, approve (tickets a person approves) or auto. Success means a trader can see what ran today, what it decided, what filled and what is next, and can trust that real money only moves through every check.

## Positioning

Research rules and live risk controls live in the same system. A strategy reaches real money only after it survives the lab's tests, a paper period and the live stage gates. Halts, the kill switch and broker reconcile checks sit in front of every order.

## Operating Context

- The trading day is the rhythm: pre-open checks, the open, the close, the scheduled tick and its next run.
- Brokers: Interactive Brokers for live trading, eToro by its official API, DEGIRO by CSV import only. The simulated broker is the default, and a trader can use Stonks with no broker at all, getting only Telegram signal alerts.
- Alerts reach people by web push, email, Telegram and their own webhook.
- The console is one of four front ends on the same service layer, next to the CLI, the REST API and an MCP server. A local-LLM assistant acts through the same tools with the signed-in user's permissions and only drafts orders.

## Capabilities and Constraints

- Angular console in `web/`, an installable PWA, served by the FastAPI app.
- Pages: Today and dashboard, strategies, lab, Strategy Studio, data, orders and tickets, shadow books, go-live, health, the live intraday engine, settings.
- Every page must work on a phone: a collapsing nav under about 768px, one column at 360 to 430px, no horizontal page scroll, 44px touch targets, no hover-only actions.
- Actions that move real money need a confirmation, and some need a typed phrase or a fresh second factor.

## Brand Commitments

The console identity is binding (owner decision, 2026-09-26):

- **Trading day as the spine.** A slim market-session strip on every page shows pre-open, open, close and the next scheduled run with a live countdown. Home is "Today", a blotter in time order. Halts turn the strip red everywhere.
- **Tape and ticket.** Monospaced tabular figures for prices and quantities, solid B and outlined S side tags, a thin fills tape on Today, confirmation dialogs styled as order tickets stamped PAPER or LIVE.
- **Brass means real money.** Brass appears only for real money: live equity, the LIVE stamp, the kill switch ring and the headline figure. Paper and research stay in cool greys and blues. One condensed display face with tabular digits for headline figures. The favicon's rising line is the loader and the empty-state mark.

Copy is plain, short English with no em dashes.

## Evidence on Hand

No customers, testimonials or published performance exist. Never invent returns, win rates or user counts. Strategy results shown in the console come only from the lab and the ledger.

## Product Principles

1. Real money is never ambiguous: paper and live always look different.
2. Safety before speed: halts, kill switches and confirmations are always one step away and never hidden.
3. Show the day: what ran, what it decided, what filled, what is next.
4. Phones are a first-class place to use the console.
5. Simple for traders: plain words, no unexplained jargon.

## Accessibility & Inclusion

Touch targets of at least 44px, no information carried by hover alone, and paper and live told apart by text stamps as well as colour.
