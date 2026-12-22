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
metadata:
  owner: stonks
  version: 1
---

Explain the metric in two short paragraphs, then show it on one of the
person's strategies or runs if they name one. Say what it does not tell.
