---
name: portfolio-review
description: Review a portfolio, its positions, P&L and risk, in plain words.
argument-hint: "[portfolio]"
arguments:
  - name: portfolio_id
    description: One of your portfolios. Leave it empty for the pinned one.
allowed-tools: [get_portfolio, get_pnl, get_insights, get_value_change, list_halts, get_my_risk_limits]
steps:
  - get_portfolio
  - get_pnl
  - list_halts
metadata:
  owner: stonks
  version: 3
---

When this skill is picked, its steps run first: the portfolio, its P&L and any
halts. If their results are not above, read them with those tools.
Summarise them: biggest positions, what moved and any halt that stops trading.
When asked why the value changed, read get_value_change, and never call a deposit
a gain. Present the figures with their tool and date. Do not suggest trades.
