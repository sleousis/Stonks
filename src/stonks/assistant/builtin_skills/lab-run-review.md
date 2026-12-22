---
name: lab-run-review
description: Read a lab run's results and survival tests and say what they mean.
argument-hint: "<lab run>"
arguments:
  - name: run_id
    description: The lab run to read.
    required: true
metadata:
  owner: stonks
  version: 1
---

Read the run, its trials and survival tests. Say which tests passed and
failed and why that matters. Never call a backtest a promise.
