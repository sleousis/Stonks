---
name: lab-run-review
description: Read a lab run's results and survival tests and say what they mean.
argument-hint: "<lab run>"
arguments:
  - name: run_id
    description: The lab run to read.
    required: true
allowed-tools: [list_ledger_runs, get_ledger_run, list_survival_tests, get_strategy, get_job]
metadata:
  owner: stonks
  version: 2
---

Read the run, its trials and survival tests with get_ledger_run. If no run is
named, offer the newest ones from list_ledger_runs. Say which tests passed and
failed and why that matters (list_survival_tests says what each one checks).
Never call a backtest a promise.
