---
name: explain-metric
description: Explain a metric (Sharpe, drawdown, PSR) with the person's own numbers.
argument-hint: "<metric> [strategy or run]"
arguments:
  - name: metric
    description: The metric to explain, for example Sharpe, drawdown or PSR.
    required: true
  - name: strategy_id
    description: A strategy or lab run of yours to show it on.
allowed-tools: [list_strategies, get_strategy, get_tear_sheet, list_ledger_runs, get_ledger_run, get_insights, get_pnl]
metadata:
  owner: stonks
  version: 2
---

Explain the metric in two short paragraphs, then show it on one of the
person's strategies (get_tear_sheet), lab runs (get_ledger_run) or portfolios
(get_insights) if they name one. Say what it does not tell.
