# Capacity and cost

How big a server Stonks needs, what it costs, and where it stops scaling. Roadmap 14.10. Setup is in [deploy.md](deploy.md).

Every number below was measured on one machine with `tools/benchmark.py`. VM sizes and prices are **estimates** built from those numbers. Check them on your own data before you buy.

Backtest speed next to NautilusTrader and LEAN is measured separately, see [the engine benchmark](benchmarks/engines.md).

## How it was measured

All runs use seeded, synthetic data in a temp folder. Nothing touches the network.

```bash
uv run python -m tools.benchmark storage --tickers 200 --years 10
uv run python -m tools.benchmark tick                 # 1, 5, 20 strategies, then 5 and 20 portfolios
uv run python -m tools.benchmark lab --workers 1      # quick, standard, promotion
uv run python -m tools.benchmark sweep                # 256 tasks of a second, on 1 and on 16 processes
uv run --with psutil python -m tools.benchmark api --seconds 15
uv run python -m tools.benchmark prices --seconds 60   # real-time prices on 20 open pages, and page reads beside them
uv run python -m tools.benchmark memory               # the API idle and with a lab run
uv run python -m tools.load_target                    # the load target
uv run python -m tools.benchmark all --out benchmark.json   # everything
uv run python -m tools.benchmark ingest --count 5000  # daily prices ingest
uv run python -m tools.benchmark ingest --backend parquet   # the same on the Parquet store
uv run python -m tools.benchmark ingest-history       # 27 years of 20 new tickers, Parquet store
uv run python -m tools.benchmark bars                 # bar reads, alone and during an ingest
uv run python -m tools.benchmark risk --positions 100 # risk step, every rule on
uv run python -m tools.benchmark construction         # orders for one book, 500 tickers, 10 strategies
uv run python -m tools.benchmark tickets --batch 50   # ticket approval
uv run python -m tools.benchmark options --count 200  # one expiry's IV and Greeks
uv run python -m tools.benchmark registry --count 10000 --versions 100
uv run python -m tools.benchmark preview --positions 100 # manual order preview, paper and at a fake broker
uv run python -m tools.benchmark books-tick --ticks 4      # the tick beside a journal read of 50,000 fills (warns over 10%)
uv run python -m tools.benchmark rules                # one backtest of two Studio templates
uv run python -m tools.benchmark permutations         # one MCPT permutation sample, 10 tickers by 500 bars
uv run python -m tools.benchmark swing                # investments_swing, classic vs playbook (REQ-STRAT-CAT-20)
uv run python -m tools.benchmark tick-full            # 20 strategies, 50 portfolios, 500 tickers
uv run python -m tools.benchmark tick-reads           # signal phase of 20 strategies on 100 tickers, with a read counter
uv run python -m tools.benchmark reads --clients 20   # reads by 20 signed-in people
uv run python -m tools.benchmark reads --aged        # the same on a state file with a year of use in it
uv run python -m tools.benchmark aged                 # the reads behind Today on a year-old state, and the daily clean-up (warns only)
uv run python -m tools.benchmark books                # every books page's read with 5,000 fills, against 2 s (warns only)
uv run python -m tools.benchmark books-large          # journal, tax and behaviour reads with 50,000 fills, against 5 s (warns only)
uv run python -m tools.benchmark password             # one password hash, against 0.2 to 0.5 s (warns only)
uv run python -m tools.benchmark actions              # kill switch, ticket approval, order preview
uv run python -m tools.load_jobs                      # reads while lab runs work
uv run python -m tools.benchmark_gate                 # the CI slowdown gate
uv run python -m tools.release_bench --report release-bench.md   # the release benchmark on the home PC (warns only)
uv run python -m tools.backup_load --url URL --token TOKEN   # a backup of the full lake, with the health and order pages read meanwhile
uv run python -m tools.page_reads --url URL --token TOKEN   # the options and engine pages' reads against 500 ms (warns only)
uv run python -m tools.benchmark engine                 # every engine book's decision step per minute bar close, 500 tickers, against 5 s (warns only)
```

- **Storage**: random-walk daily bars for N tickers over Y years, stored in the DuckDB bar table, then moved to Parquet. Bytes divided by ticker-years.
- **Tick**: 30 tickers, 320 days of bars, Momentum strategies (active, followed by `pf_default` in paper mode) and extra paper portfolios that follow every strategy. Four real ticks on four days after one warm-up tick. Median time, and state DB growth per tick.
- **Lab**: Momentum on 10 tickers over 500 days, random tuner with 10 trials, one run per survival preset.
- **API**: the seeded e2e stack (`tests/e2e/stack.py`) runs `stonks serve`. `tools/api_load.py` sends 4 clients for 15 s, each reading health, portfolio, strategies, orders, ticks and jobs with 0.1 s between requests. Three rounds: idle, while a lab run runs inside the API, and while the same run runs on a lab worker (roadmap 14.9). Memory is the resident size of the process tree.

Machine: AMD Ryzen 9 9950X (16 cores, 32 threads), 31 GB RAM, Windows 11, Python 3.13. A small cloud vCPU is slower, often by 2x or more, so the sizes below keep a wide margin.

## What we measured

### Storage

| Store | Bytes per ticker-year of daily bars |
|-------|-------------------------------------|
| Parquet bar store | about 12 KB |
| DuckDB bar table | about 23 KB |
| Empty migrated lake | 2 MB once |

So 5,000 tickers over 20 years (100,000 ticker-years) take about 1.2 GB in Parquet or 2.3 GB in DuckDB. Hourly bars have about 7 rows per trading day, so expect about 7 times more per ticker-year (estimate).

The state DB grows by 2 to 4 KB per strategy per tick, plus about 2 KB per extra portfolio. 20 portfolios following 5 strategies added about 70 KB per tick, under 20 MB a year.

### A year of use

A state file gains about 750 trading runs, 130,000 scheduler runs and tens of thousands of notifications a year. `tools.benchmark aged` writes that into a fresh state (338 MB) in about 4 seconds, then times the reads behind Today, the schedule and the audit log. Every read takes under 20 ms on it, against a budget of 100 ms. The daily clean-up of 2,500 old notifications holds the file for at most 0.09 s at a time. Measured on 2026-12-31 on a busy machine.

### Engine decision step

Every book's decision step for one minute bar close, the budget of `[engine] decision_budget_seconds` (REQ-ADV-ENGINE-13). 500 tickers on two sessions of random-walk minute bars, a minute momentum strategy that reads each ticker through the decision's point-in-time view, and 3 books that build orders through the construction pipeline. 60 bar closes timed, the lake read afresh at each one as a live run does.

| Tickers | Books | p50 | p95 | Max | Budget |
|---------|-------|-----|-----|-----|--------|
| 500 | 3 | 1.50 s | 1.67 s | 1.75 s | 5 s |

Measured on the home PC on 2026-12-15. Over the budget the section prints a warning and still exits 0.

### Real-time prices on open pages

20 signed-in people, each with 50 symbols on an open page, every symbol trading once a second, and the common pages read beside it (REQ-LEAD-LIVE-6). The time runs from the vendor's send to the arrival at the page.

| Case | p50 | p95 | p99 or max | Target |
|------|-----|-----|------------|--------|
| A price reaches an open page | 0.27 s | 0.51 s | 1.55 s max | p95 under 2 s |
| Page reads while prices stream | 41 ms | 127 ms | 552 ms p99 | p95 under 150 ms, p99 under 500 ms |
| The same reads with no prices, same hour | 42 ms | 145 ms | 324 ms p99 | the same |

Measured on the home PC on 2026-12-28 with other work running. The p99 of the reads is just over its target and needs a run on a quiet PC. Two things keep the reads fast: all open consoles share one read of the console versions, and who may see the prices is read once for everyone.

### Tick

| Active strategies | Portfolios | Seconds per tick |
|-------------------|------------|------------------|
| 1 | 1 | 0.16 |
| 5 | 1 | 0.57 |
| 20 | 1 | 2.13 |
| 5 | 5 | 0.76 |
| 5 | 20 | 1.33 |

About 0.1 s per strategy on 30 tickers, and about 0.04 s per extra portfolio. Strategy time grows with the universe, so a 500-ticker universe costs roughly 1.5 to 2 s per strategy (estimate, linear). The tick runs once a day, so it is never the limit.

### Signal phase reads

Every strategy of a tick reads bars through the tick's one point-in-time session, so a ticker's history and its corporate actions are read once per tick, however many strategies score it (performance plan row 1). The tick scores in its own process by default (`[production] scoring_workers = 1`, row 10).

| Case | Before | After | Budget |
|------|--------|-------|--------|
| `tick-reads`: 20 Momentum strategies, 100 tickers, median of 3 signal phases | 13.5 s, 20 bar and 20 corporate-action reads per ticker | 0.76 s, 1 and 1 | At most 1 bar read and 1 corporate-action read per ticker per tick, a hard count (`tests/unit/test_ranker_pit.py`) |
| Same signal phase through a 4-process pool | 6.8 s | Off by default | Serial 0.68 s |

Measured on the home PC on 2026-12-21 with seeded random-walk bars (320 days).

### Lab

| Preset | Survival tests | Seconds (1 process) |
|--------|----------------|---------------------|
| quick | 2 | 3.8 |
| standard | 7 | 15.7 |
| promotion | 15 | 241 |

These rows are one process from start to end. Earlier rows here were lower because `--workers 1` only held the tuner to one process: the survival tests still started pools on every core. Now `[lab.parallel] max_workers` caps every pool in the run.

With pools of 4 processes for the survival tests, the same promotion run took 82 s. The target is under 120 s on 4 processes (REQ-QUAL-PERF-6). On 2026-12-13 it took 119.4 s while other heavy work ran on the PC, so it has no margin left and needs a new reading on an idle machine. The quick and standard runs were no faster with a pool, because starting it costs as much as it saves. The pool pays off once one task takes seconds.

The rows above are from before every preset ran the look-ahead check (REQ-LAB-SURV-18). It adds this to a quick run, measured with and without it on 2026-12-28, one process, while other work ran on the PC:

| Strategy | Tickers x days | Trials | Quick run without | Quick run with |
|----------|----------------|--------|-------------------|----------------|
| momentum | 10 x 500 | 10 | 1.6 s | 2.2 to 2.5 s |
| momentum | 100 x 1,250 | 10 | 16.7 s | 22.7 s |
| learning_ranker (trains a model) | 10 x 500 | 5 | 910 s | 956 s |

The added time is the same in every preset, so it is a small part of a standard or promotion run. It depends on tickers and history, not on trials. A strategy that learns is trained twice on each of its 2 days, so its check costs about four fits plus the scoring.

Run time grows with tickers, bars and trials. A promotion run on 100 tickers over 5 years with 50 trials is more than 100 times the work of the promotion row, many hours on one core (estimate). Give lab work several cores.

### A sweep on many processes

`tools.benchmark sweep` runs the same 256 backtests of at least one second each on 1 process and then on 16, through the lab's own pool. It reports both times, the speedup, whether every score is the same, and the lowest free memory while the pool ran. The target is 10 times faster on 16 processes with free memory above `[lab.parallel] memory_reserve_gb` (REQ-LEAD-SPEED-7). It has no figure here yet: it has to run on the reference PC with nothing else running, takes about 5 minutes and uses every core.

### Memory and API latency

| Process | Resident memory |
|---------|-----------------|
| API (`stonks serve`), idle | 245 MB, and 360 MB on 2026-12-13 |
| API after the load test | 250 MB |
| API with a lab run inside | 293 MB, and 402 MB on 2026-12-13 |
| Lab worker with a lab run | 258 MB |

The target is under 400 MB idle plus 50 MB for each running job (REQ-QUAL-PERF-9). The second figures come from `tools.benchmark memory`, which reads the common pages once first. They are close to the limit, so the gate below watches them.

| Round (4 clients) | p50 | p95 | p99 | Requests/s |
|-------------------|-----|-----|-----|------------|
| Idle | 15 ms | 35 ms | 51 ms | 34 |
| Lab run inside the API | 24 ms | 50 ms | 54 ms | 32 |
| Same run on a lab worker | 10 ms | 32 ms | 34 ms | 35 |

A lab run inside the API made the median read 60 % slower. On the worker the API answered as fast as idle. This run used one process. A run that uses every core hurts more, which is why the worker has its own CPU limit and a lower CPU weight.

### Reads beside running jobs

`uv run python -m tools.load_jobs` starts the seeded e2e server and measures three rounds: one signed-in person, then 4 clients beside one lab run, then 10 signed-in people beside two lab runs, each person opening about a page a second at moments of their own. Measured on the same PC on 2026-12-13, while other work ran on it.

| Round | p95, jobs inside the API | p95, jobs on lab workers | Target |
|-------|--------------------------|--------------------------|--------|
| 1 person, no job | 35 to 46 ms | 38 to 53 ms | none |
| 4 clients, 1 lab run | 63 to 78 ms | 79 ms | under 100 ms (REQ-OPS-PERF-3), met |
| 10 people, 2 lab runs | 53 to 72 ms | 52 to 70 ms | none |
| 10 people against one person | 1.3 to 1.9 times, 1.6 in the middle | 1.2 to 1.7 times, 1.4 in the middle | 1.5 times (REQ-API-OPS-7), met on workers in most runs, not inside the API |

The last two rows are six runs. When ten people never click at the same moment the ratio inside the API is 1.34 to 1.47.

The jobs and the requests share one Python process, where one thread runs at a time. Python lets a busy thread keep its turn for 5 ms, so each step of a read waited behind the lab runs: with that setting the ten people waited 3.5 times as long as one person. `[api] switch_interval_ms` (0.2) makes turns shorter. Two threads of pandas work took no longer with it. Shorter still (0.1 and 0.05) was no better. Use a lab worker when many people read while labs run. A GitHub runner has too few cores for this test: its ratio was 6.2, so CI prints the ratio and does not judge it.

**The trading run goes first.** A journal read of a 50,000-fill book is about two seconds of plain Python. Read again and again beside the tick (5 strategies, 5 portfolios, 30 tickers), it took the median tick from 1.37 s to 6.60 s on 2026-12-14 (four pairs, `benchmark books-tick`, with Python's own 5 ms turns). Long books reads now work in 2 ms slices and rest 50 ms between them while a tick runs (`src/stonks/core/give_way.py`), at most 10 s of rest per read and run. With that and the API's 0.2 ms turns the same ticks take 1.31 s alone and 1.30 s beside the read. The read itself then takes about 2.8 s.

### Load target

Sign-up is open, so the home PC has a written load it must carry (REQ-OPS-PERF-11): **20 people signed in at once, sending 40 requests a second together**. That is each of them opening Today, with its 12 reads, about every 6 seconds.

`tools/load_target.py` proves it on the seeded e2e stack. 20 traders, each with a portfolio and a full cost password hash, sign in at the same moment. Then they all keep opening Today, and a trading run starts in the middle.

| Step | Budget | Measured 2026-12-13 |
|------|--------|---------------------|
| Sign-in, password and code, everyone at once | p95 under 2 s | p95 1.03 s |
| Today, one read | p95 under 150 ms, p99 under 500 ms | p95 51 ms, p99 62 ms |
| Today, while the trading run works | the same | p95 55 ms, p99 95 ms |
| The trading run under that load | under 5 s | 0.4 s |

No request failed. The stack has a small lake (5 tickers) and 4 active strategies, and the 20 books follow none of them, so a real trading run takes longer. Measuring on the full lake is left to the owner.

Use `--people` and `--rps` to look for the ceiling, and `--strict` to exit 1 on a missed budget.

### Throughput

Measured on the same PC, best of several runs.

| Case | Size | Result | Target |
|------|------|--------|--------|
| Daily prices ingest | 200 tickers, a year of history each | 9.1 s, 45 ms a ticker | 5,000 tickers in under 10 min (REQ-DATA-STORE-16) |
| Daily prices ingest | 5,000 tickers, 260 days of history each, 3 days | median 395 s, slowest 431 s, 79 ms a ticker (2026-12-19, about 6 GB free memory) | 5,000 tickers in under 10 min (REQ-DATA-STORE-16) |
| Daily prices ingest, Parquet store | 100 tickers, a year of history each | 7.6 s, 76 ms a ticker (2026-12-21) | the same |
| Whole-history ingest, Parquet store | 5 new tickers, 27 years each | 4.3 s, 0.86 s a ticker (2026-12-21) | none yet: performance plan row 28 aims under 0.1 s a ticker |
| Bar read, `GET /api/market/bars` | 1 ticker, 20 years of daily bars, Parquet store | p95 67 ms alone, 132 ms during an ingest | p95 under 0.5 s in both cases (REQ-DATA-STORE-15, REQ-DATA-PERF-3) |
| Risk step, every rule on | 1 book, 100 positions, 100 orders, 40 rules | 0.15 s | under 1 s (REQ-PORT-RULE-23) |
| Building orders, every shipped rule on | 1 book, 500 tickers, 10 strategies, slowest of 4 constructors | 0.04 s | under 2 s (REQ-PORT-CON-20) |
| Ticket approval | 50 tickets a batch, 1,000 already decided | p95 6 ms | p95 under 2 s, broker time excluded (REQ-EXEC-TKT-17) |
| Registry reads | 10,000 strategies, 100 versions each, 1,010,000 artifact folders | slowest read 0.15 s (a version loaded from its folder against its hash), full list 0.07 s | under 1 s (REQ-STRAT-LIM-10) |
| Books reads, 50,000 fills | journal, tax and behaviour reads of one book | slowest 3.2 s (journal trades, cold), 2.6 s from the ledger cache, tax year 1.5 s, behaviour 0.8 s | under 5 s (REQ-BOOKS-PERF-3) |
| Password hash | argon2id at `[auth] password_*` (t=8, 64 MiB, 1 lane) | 0.24 s (2026-12-25) | 0.2 to 0.5 s (REQ-ACCT-OPS-3) |
| Manual preview, paper | 101 tickers in the lake, 20 previews | p95 0.06 s | p95 under 2 s (REQ-EXEC-MAN-19) |
| Manual preview at a broker | 100 positions, a fake broker that takes 0.2 s for each answer | p95 0.88 s | p95 under 5 s (REQ-EXEC-MAN-19) |
| Rule backtest, trend template | 10 names, 252 daily bars | 0.16 to 0.18 s, was 4.3 to 4.8 s | at least 15% faster than before (REQ-FLOW-SPEED-1) |
| Rule backtest, RSI template | 10 names, 252 daily bars | 0.41 to 0.43 s, was 4.8 to 5.9 s | under 0.5 s (performance plan row 5) |
| Block values, first open | 20 names, 500 bars shown, RSI and trend templates with holdings | 0.08 to 0.18 s, was 0.42 to 0.53 s | under 2 s (REQ-FLOW-SPEED-2) |
| Block values, one setting changed | The same, a new setting each time, warm cache | p95 0.11 to 0.12 s for the RSI template and 0.06 to 0.07 s for the trend one, was 0.23 to 0.35 s | p95 under 300 ms (REQ-FLOW-SPEED-2) |
| Block values with company figures | 20 names, 500 bars shown, 84 quarterly reports a name, two figures and a mean | 0.8 to 0.9 s first open after a 0.7 to 0.8 s read of the reports, then a day step p95 0.07 to 0.09 s | under 2 s, p95 under 300 ms (REQ-FLOW-SPEED-2, REQ-FLOW-TRACE-4) |
| Block values, one day step | The same, the day before each time, warm cache, with the next signal and why | 0.08 to 0.09 s first open, then p95 0.05 s | p95 under 300 ms (REQ-FLOW-TRACE-4) |
| Block values, one day step in the app | 500 names over 5 years in the lake, no stored universe, trend template, the day before each time | 1.4 to 1.5 s first open, then p95 0.08 to 0.09 s, was 0.15 to 0.18 s, with the worker and the answer as JSON. The console adds a 60 ms wait | p95 under 300 ms with the wait (REQ-FLOW-TRACE-4) |
| Quick test, RSI template | 20 names, 1,260 daily bars | 3.0 to 3.5 s, 4.5 to 5.0 s with the indicator memo alone, 20 to 62 s bar by bar | under 10 s (REQ-FLOW-SPEED-3) |
| Flow check and compile | 40 blocks | p95 0.7 to 1.2 ms | part of opening within 2 s (REQ-FLOW-SPEED-6) |
| A 40-block flow ready to edit | The console in Chromium, files cached from the sign-in | 0.79 to 1.08 s on a desktop, 1.98 to 2.22 s on a phone with a 4x slower CPU over Fast 4G | 2 s on a desktop, 3 s on a phone (REQ-FLOW-SPEED-6) |
| Connecting on a 100-block map | Chromium on the development PC, at p75 | 72 to 143 frames a second with its graphics card on a 144 Hz clock, the same with a 4x slower CPU. 60 without a graphics card, the most it can draw | 50 on a desktop, 30 on a tablet (REQ-FLOW-SPEED-4) |
| Zooming a 100-block map | The same | 141 to 143 frames a second with its graphics card, 60 without. With a 4x slower CPU 29 to 72, the first zoom being the slowest, was 21 to 36 | 50 on a desktop, 30 on a tablet (REQ-FLOW-SPEED-4). No real tablet measured |
| Ticks and health with previews non-stop | 30 names, 10 tick jobs, 3,000 `/api/health` calls, 2 people changing the day every 250 ms | tick -4% to +2%, health p95 +2% to +3% (3.1 to 3.2 ms) | under 10% each (REQ-FLOW-LIVE-7) |
| Lab permutation sample (MCPT, vs_random, stress) | 10 names, 500 daily bars, momentum, one process | 0.17 to 0.18 s, was 0.98 to 1.09 s | under 0.5 s a sample (performance plan row 3) |

- **Rule backtests.** Each decision has its own view of the lake, and a rule strategy asked the lake for every ticker's asset class again in each view. It now asks once per run. Old and new code were timed in turns on the same PC on 2026-12-14, each the best of three, while other work ran. The orders are the same.
- **Rule indicators.** A rule strategy used to work out every indicator again over the whole window on every bar. The indicator memo works out 256 windows at once, one window per column of a pandas frame, and keeps them for the run (`strategies/rules/memo.py`). Each entry is keyed by ticker, interval, the window's last bar and its price and volume adjustment factors, so the values are bit for bit the old ones, also across splits and dividends. Measured on 2026-12-21 with the `rules` case's lake, the old and new path in turns in one process, four runs each: trend template 0.98 to 1.07 s down to 0.21 to 0.22 s, RSI template 1.99 to 2.06 s down to 0.41 to 0.45 s. The reports were identical. A run now reads the rule's whole series first, and the memo serves the replay of a held position. Timed in turns on 2026-12-23 with the processor 53% busy: 0.16 to 0.18 s against 0.24 to 0.26 s for the trend template and 0.41 to 0.43 s against 0.46 to 0.51 s for the RSI one, and over 20 names and 5 years 0.8 to 1.0 s against 2.1 to 2.2 s and 3.0 to 3.5 s against 4.5 to 5.0 s.
- **Block values.** `uv run python -m tools.benchmark flow` times them in one process, as the preview worker runs them, on synthetic bars. Measured on 2026-12-22 with the processor 50% to 93% busy with other work. A change works out only the measure it touches, and the holdings replay reads the same kept series. Averages, highs, lows and RSI run over all the windows of a name in one pass, with the same numbers bit for bit, which took a changed RSI setting from 0.35 s to 0.11 s at p95. A day step reads measures kept in pieces of 256 bars, so it works out nothing again. These are times in the worker alone: the lake read and the API call are not in them.
- **Company figures.** `bench_flow_figures` in `tools/benchmark.py` reads the reports of 20 names and works two figures out for 500 bars. What the reports say is worked out once for each stretch of days on which it cannot change, and only the columns the figures read travel to the worker. The app keeps the reports for 5 minutes, so only the first open reads them. The `company_figures_as_filed` case adds every line item as filed with the SEC, which is read before the vendor's. Merged on frames for each stretch, as a single decision does it, the first open took 41.9 s. As arrays (`store/filed_series.py`) it takes 1.5 s, against 0.5 s without filings, measured one after the other on 2026-12-25 while other work ran.
- **Permutation samples.** Each MCPT, vs_random and stress sample used to build a new migrated lake, about 1 s of each 1.1 s sample. A worker now builds one scratch lake and swaps only the bars for each sample (`lab/scratch_lake.py`). Old and new code were timed in turns on the same PC on 2026-12-21, 20 samples each, twice. The first sample of a worker still builds the lake (0.5 s). The scores are the same on fixed seeds (`tests/integration/test_lab_scratch_lake.py`).
- **A day step in the app.** `bench_flow_day_step_app` in `tools/benchmark.py` asks the app for the day before, 30 times, on a seeded lake of 500 names. A step reads the names and their bars from memory and opens no lake. It turns off the pause for low memory, which is its own rule. Measured twice on 2026-12-22 with the processor 57% busy with other work.
- **Previews under load.** `bench_flow_load` in `tools/benchmark.py` runs tick jobs and `/api/health` in one app, in turns alone and while people change previews as fast as the console asks. Previews pause while a tick job runs, a paused request reads nothing, and the worker runs below normal priority. Run alone against itself, the same benchmark moves ticks by up to 4% and the health p95 by up to 2.5%. A preview shares the app process with the health check, so it does little there: one read of the state, no lake once the names and bars are in memory, and no check of the flow, which the worker does. Before that the health p95 grew 13% to 18%. Measured three times on 2026-12-22 with the processor 50% busy with other work and free memory under 8 GB.
- **Opening a big flow.** `tests/e2e/test_journeys_studio_open_speed.py` opens a 40-block draft and times it to the frame after its first block can be opened, measured three times on 2026-12-22. CI runs it too and only warns over the budget.
- **Ingest.** The full 5,000-ticker run took 6.6 minutes (median of 3 days, slowest 7.2 minutes) on the owner PC, under the 10-minute limit. That is 79 ms a ticker, not the 45 ms the 200-ticker run gave, so the cost grows a little with the lake. The PC had other work and about 6 GB free memory during the run. Most of the time is one DuckDB upsert per ticker. Skipping the instrument insert for tickers the lake already knows made the run 40% faster.
- **Risk step.** The portfolio volatility rule took 1.5 s of a 1.55 s step before this change: pandas worked out the covariance of every pair at every bar. It now computes only the last one, with the same numbers. The slowest rule is now style exposure, about 0.1 s.
- **Bar reads.** A read never waits for a writer: readers take no lock, and a writer moves whole files into place. During an ingest in the same process the p95 grows because both share the processor, and it stays under the same 0.5 s limit. `tests/integration/app/test_reads_during_writes.py` fails when either p95 passes it.
- **Slow rules.** The risk step times every rule. A rule over 0.1 s for one book logs `risk.rule_slow` with its name and seconds, and a step over 1 s logs `risk.step_slow` with its slowest rule.
- **Registry and books.** Measured on the owner PC on 2026-12-21, one run each, while other work ran. Seeding the 10,000 by 100 registry with its folders took 14 minutes. The journal read of 50,000 fills took 5.3 s before each leg's bar check moved to one pass over arrays (`Excursions.day_span`).

### Start-up

`python -m tools.benchmark startup` imports `stonks.config`, `stonks.cli` and `stonks.api.app` in a fresh interpreter, three times each, and keeps the best time with warm bytecode. It also reports the process memory after the import and which of scipy, the Alpaca SDK, the MCP SDK and optuna got loaded. Over budget prints a warning and still exits 0. Measured on the home PC on 2026-12-21 while other work ran on it (performance plan rows 4 and 15).

| Import | Before | After | Budget |
|--------|--------|-------|--------|
| `stonks.config` | 1.68 s, 185 MB, loads scipy and Alpaca | 0.60 to 0.75 s, 119 MB, none of them | under 0.5 s |
| `stonks.cli` | 1.56 s, 197 MB, loads scipy and Alpaca | 0.77 to 0.92 s, 137 MB, none of them | none |
| `stonks.api.app` | 5.3 s, 316 MB, loads all four | 3.1 to 4.8 s, 292 MB, scipy only | under 250 MB |

- `tests/unit/test_import_diet.py` fails when `stonks.config` or the CLI loads scipy, Alpaca, MCP or optuna again.
- pandas still loads with `stonks.config`, through the risk rule settings, the store and the feature helpers. That is most of what is left above the 0.5 s budget.
- Without bytecode the API import took 8.8 to 12.5 s against 3.5 to 4.0 s warm. The deployer and the installer now run `uv sync --compile-bytecode`, so the first start after a deploy is warm.

### Large ticks and API latency on the home PC

Measured on the owner's home PC on 2026-12-14 with `python -m tools.benchmark reads`, `actions` and `tick-full`, one run each, while tests and other work ran on it. A quiet PC is faster.

| Case | Result | Target |
|------|--------|--------|
| Tick, 20 strategies, 50 portfolios, 500 tickers | 66 s | under 5 min (REQ-QUAL-PERF-5) |
| Reads by 20 signed-in people, p95 | 70 ms | under 150 ms (REQ-QUAL-PERF-1) |
| Reads by 20 signed-in people, p99 | 111 ms | under 500 ms (REQ-QUAL-PERF-1) |
| Kill switch, p95 | 0.08 s | under 1 s (REQ-QUAL-PERF-2) |
| Approval of 50 tickets, p95 | 0.12 s | under 2 s (REQ-QUAL-PERF-2) |
| Order preview, paper, p95 | 0.09 s | under 2 s (REQ-QUAL-PERF-2) |
| Order preview, live, p95, a broker that takes 0.25 s an answer | 0.69 s | under 5 s (REQ-QUAL-PERF-2) |

The seeded data is synthetic and the lake is small, so these are not numbers of the running app.

### Large ticks and API latency on the CI runner

Measured by the slowdown gate on a GitHub Linux runner (2026-12-14), one run. These are not numbers of the home PC, which are above.

| Case | Result | Target |
|------|--------|--------|
| Tick, 20 strategies, 1 portfolio | 1.71 s | under 5 s |
| Tick, 5 strategies, 20 portfolios | 0.92 s | under 5 s |
| Tick, 20 strategies, 50 portfolios, 500 tickers | 16 s | under 5 min |
| Reads by 20 signed-in people, p95 | 24 ms | under 150 ms |
| Reads by 20 signed-in people, p99 | 35 ms | under 500 ms |
| Kill switch, p95 | 18 ms | under 1 s |
| Approval of 50 tickets, p95 | 18 ms | under 2 s |
| Order preview, paper, p95 | 27 ms | under 2 s |
| Order preview, live, p95, broker time excluded | 40 ms | under 5 s |

## Slowdown gate

`tools/benchmark_gate.py` runs these cases, most of them small, and compares them with `tools/benchmark_baseline.json`. CI runs it in the `benchmark` job on every push to main, nightly, and on a pull request that changes the gate's own files.

| Case | What runs | Limit | On a breach |
|------|-----------|-------|-------------|
| tick | 5 strategies, 1 portfolio, 30 tickers, best of 5 ticks | 1.25x baseline | CI fails (REQ-OPS-PERF-7) |
| tick_20_strategies | 20 strategies, 1 portfolio, 30 tickers, best of 4 ticks | 1.25x baseline, warns over 5 s | CI fails (REQ-OPS-PERF-2) |
| tick_20_portfolios | 5 strategies, 20 portfolios, 30 tickers, best of 4 ticks | 1.25x baseline, warns over 5 s | CI fails (REQ-OPS-PERF-2) |
| tick_full | 20 strategies, 50 portfolios, 500 tickers, best of 2 ticks | 1.5x baseline or over 5 min | warning (REQ-QUAL-PERF-5) |
| ingest | daily prices for 300 tickers, best of 3 days | 1.5x baseline | CI fails (REQ-DATA-STORE-16) |
| screener | every screen metric on 5,000 synthetic tickers with 300 days of bars, best of 3 | 1.5x baseline, warns over 2 s (4 s on a home PC, see docs/universes.md) | CI fails (REQ-UNIV-SCR-12) |
| ingest_parquet | daily prices for 100 tickers on the Parquet store, best of 3 days | 1.5x baseline | CI fails (REQ-DATA-STORE-16) |
| ingest_history | 27 years of 5 new tickers on the Parquet store, best of 2 runs | 1.5x baseline | CI fails (REQ-DATA-STORE-16) |
| swing_ratio | a year of `investments_swing` on 60 names, the playbook defaults against the classic rules, best of 2 | over 1.5x the classic time | warning (REQ-STRAT-CAT-20) |
| risk | one book, 100 positions, every rule on | 1.5x baseline or over 1 s | warning |
| tickets | p95 of 20 approvals of 50 tickets | 1.5x baseline or over 2 s | warning |
| registry | slowest read with 2,000 strategies and 20 versions each | 1.5x baseline or over 1 s | warning |
| preview_paper | p95 of 20 manual previews on a paper book | 1.5x baseline or over 2 s | warning |
| preview_live | p95 of 20 previews at a fake broker, 0.1 s an answer | 1.5x baseline or over 5 s | warning |
| reads_p95, reads_p99 | 20 signed-in people reading console pages for 20 s, about a second between reads | 1.5x baseline or over 150 ms, 2x baseline or over 500 ms | warning (REQ-QUAL-PERF-1) |
| kill_switch | p95 of 20 kill switch calls | 1.5x baseline or over 1 s | warning (REQ-QUAL-PERF-2) |
| ticket_approval | p95 of 20 approvals of 50 tickets over HTTP | 1.5x baseline or over 2 s | warning (REQ-QUAL-PERF-2) |
| preview_paper_http | p95 of 20 order previews of a paper book over HTTP | 1.5x baseline or over 2 s | warning (REQ-QUAL-PERF-2) |
| preview_live_http | p95 of 20 live previews over HTTP through a fake broker that answers at once | 1.5x baseline or over 5 s | warning (REQ-QUAL-PERF-2) |
| reads_lab | p95 of 4 clients while a lab run works in the API | 1.5x baseline or over 100 ms | warning |
| reads_people | p95 of 10 people beside 2 lab runs, against one person alone | 1.5 times, on a PC only | warning |
| option_pricing | p95 of 20 solves of one expiry's IV and Greeks, 200 contracts | 1.5x baseline or over 2 s | warning (REQ-ADV-OPTPRICE-10) |
| lab | promotion preset, 10 tickers, 500 days, 10 trials, 4 workers | 1.5x baseline or over 120 s | warning (REQ-QUAL-PERF-6) |
| api_idle | memory of the API after its pages were read | 1.2x baseline or over 400 MB | warning (REQ-QUAL-PERF-9) |
| api_lab | the most it holds with one lab run inside | 1.2x baseline or over 450 MB | warning (REQ-QUAL-PERF-9) |
| sign_in, today, tick_load | the [load target](#load-target) | 1.5x baseline or over its budget | warning (REQ-OPS-PERF-11) |

- **Home PC budgets.** The lab, option pricing, sign-in, Today and tick load budgets are written for the owner's PC. CI compares those cases with its own baseline only.
- **Memory.** Megabytes are compared as they are, without the calibration. Growth under 15 MB is ignored.
- **Calibrated.** Every time is divided by a fixed calibration run (Python, numpy, pandas and SQLite work) on the same machine. A slower runner does not read as a slower Stonks.
- **Per machine.** The baseline keeps one entry per machine: `ci-linux` for the GitHub runner (stored from the first CI run) and `local-windows` for a PC (not stored yet). A machine without an entry passes with a notice.
- **Noise.** A case that would fail CI is measured once more and keeps its better time. A slowdown under 5 ms is ignored.
- **Warn, never block.** Everything except the tick and ingest cases only warns, as the owner decided (EXEC11, QUAL11). A warning case that cannot run is reported as a warning too.
- **New baseline.** After a change that is meant to be slower, or on a new machine, run `uv run python -m tools.benchmark_gate --update` there and commit the file. For CI, the `benchmark-gate` artifact of each run holds its entry, ready to paste under `machines`. GitHub hands out faster and slower runners, and the calibration does not cancel all of the difference: the tick reads up to 1.4 times higher on a fast one. Take the entry from a run with a `calibration` under 0.04 s, or a blocking case can fail on a fast runner with no change in the code. A new case needs its entry before its pull request can pass.

## Release benchmark

For each release the owner runs `uv run python -m tools.release_bench --report release-bench.md` on the home PC before the tag (the release checklist in CONTRIBUTING.md). It runs `tools.benchmark all` (storage, tick, lab and API, about ten minutes), and compares the figures behind the budgets above with `tools/release_bench_baseline.json`: the tick times, the lab runs, the API's p95 and p99 and its memory, and the lake's bytes per ticker-year (REQ-QUAL-PERF-8).

- **Warns past 20 %.** A figure more than 1.2 times its baseline prints a warning. The command always exits 0, so it never blocks a release (owner decision QUAL11).
- **Calibrated.** Times are divided by the same calibration run as the slowdown gate. Memory and bytes are compared as they are. Changes under 50 ms, 5 ms of latency or 15 MB are ignored.
- **Baseline.** One entry per machine under `local-<system>`. With no entry the run passes with a notice. After a release that is meant to be slower, or on a new PC, run it with `--update` and commit the file. `--input FILE` judges a stored `tools.benchmark all` run instead of measuring again.

## Full lake on the home PC

Not measured yet (REQ-OPS-PERF-8, REQ-OPS-PERF-10). The owner runs these on the PC that holds the full lake, with the app running and an admin's API token:

```bash
uv run python -m tools.backup_load --url http://127.0.0.1:8001 --token $STONKS_API_TOKEN   # backup size and time, health and order pages during it
uv run stonks backup offsite drill          # restore time from the bucket
uv run python -m tools.release_bench --report release-bench.md
```

The first one starts a normal backup, reads `GET /api/health` and `GET /api/orders` until it ends and prints a table to paste here. It exits 1 when the backup takes over 1 hour, a page's p95 is over 500 ms or a read fails.

## Weekly speed check

The benchmarks above run on small, made-up lakes. The weekly speed check times the reads Stonks does most on the real, full-size lake, so a slowdown that only shows at full size is seen within a week (REQ-OPS-PERF-13).

- **Off by default.** The `speed_check` job ships off. An admin turns it on under Schedule. It then runs on Sunday at 07:00 UTC. Once it is on, Run now on the Schedule page (or `uv run stonks schedule run-now speed_check --reason "..."`) runs it at once.
- **Never the live lake.** It reads a read-only snapshot made through the lab worker's snapshot path (`src/stonks/lab/offload/snapshot.py`). Inside the app the snapshot is made fresh through the app's own lake connection, reusing one from the last day. Without the app (the `local` and `api` scheduler backends) it reads the newest existing snapshot and skips when none is from the last week. With the Parquet bar store a snapshot is the small tables plus hard links to the bar files. With the DuckDB bar table it is a full copy, so check the free disk first.
- **What it times.** The same 50 daily series every week (chosen by a hash of the ticker): opening the snapshot, each ticker's whole daily history (p50, p95 and the slowest), and the last year of all 50 in one read.
- **Where the results go.** One JSON line a run in `speed_checks.jsonl` next to the lake, and the same figures in the job run's detail on the Schedule page.
- Set `params.tickers` on the job to sample more or fewer series.

## Recommended sizes

Estimates. Prices are rough monthly figures from 2026 list prices and change often.

| Traders | VM | Lab | Disk | About per month |
|---------|----|-----|------|-----------------|
| 1 | 2 vCPU, 4 GB (Hetzner CX22 class) | in the API, or a worker with 1 CPU and 2 GB | 20 GB volume | 5 to 10 EUR (DigitalOcean about 24 USD) |
| 5 | 4 vCPU, 8 GB (Hetzner CX32 class) | worker with 2 CPUs and 3 GB | 40 GB volume | 10 to 15 EUR (DigitalOcean about 48 USD) |
| 20 | 8 vCPU, 16 GB (Hetzner CX42 class) | 1 or 2 workers with 4 CPUs and 6 GB each | 80 GB volume | 20 to 35 EUR (DigitalOcean about 96 USD) |

Add to each row:

- object storage for backups: 0 to 2 EUR
- Tailscale: free for a few users, paid seats past that
- the data plan (see limits below): 0 to about 100 USD

Why these sizes:

- The API needs about 360 MB plus about 50 MB per running job (`[api].max_concurrent_jobs`, default 2). The scheduler and Caddy add a few hundred MB. A worker needs about 250 MB plus its pool processes.
- The tick is a few seconds a day even at 20 traders. What grows with traders is lab work, and that goes to the worker.
- Keep the disk under 70 % full. Backups snapshot the data, and with the DuckDB bar table each lab snapshot copies the whole lake (two are kept). Use the Parquet bar store before you turn the worker on: its snapshots are hard links.
- For a big search, resize the VM for an hour rather than buying for the peak.

**Before Stonks gets a public address.** These sizes are for a family install. Open sign-up has no cap on people, so before the address is public (owner decision S8 keeps it private today) the owner sets the expected number of people, measures the PC or VM with `uv run python -m tools.load_target --people N`, and updates this table and the load target (REQ-QUAL-PORT-9).

### Add-ons

Optional Compose profiles need memory on top of the rows above ([deploy.md](deploy.md#profiles)).

| Add-on | Profile | Memory |
|--------|---------|--------|
| IB Gateway, paper | `ibkr-paper` | about 1 GB (a Java process, 1 GB limit) |
| IB Gateway, live | `ibkr-live` | about 1 GB |
| AI model server (Ollama) | `ai` | about 6 GB for a 7 to 8B model at 4 bit, 8 GB limit by default |

- The 1-trader 4 GB VM holds the core plus one gateway.
- Paper and live gateways at once want the 8 GB size.
- The model server does not fit a small VM. Run it on a home server with 16 to 32 GB RAM or a GPU, or point `STONKS_AI_BASE_URL` at a model endpoint elsewhere.
- A home mini PC with 16 GB RAM (Intel N100 class) holds the core, both gateways and a lab worker.

## What live trading costs a month

The full monthly bill for one trader, with market data included. Prices come from each company's own page, read on 2026-12-25, without VAT. They change, so read the page before you pay.

| What you pay for | Needed for | Price a month | Page |
|---|---|---|---|
| Stonks | Everything | Free | |
| EODHD All-in-one | Prices, statements, news and calendars | USD 99.99, or USD 999.90 a year | [eodhd.com/pricing](https://eodhd.com/pricing) |
| EODHD end of day plan | Daily prices only, in place of the plan above | USD 19.99, or USD 199.00 a year | [eodhd.com/pricing](https://eodhd.com/pricing) |
| Interactive Brokers account | Stocks and options at IBKR | Free. Each order has a fee, see below | [Commissions](https://www.interactivebrokers.ie/en/pricing/commissions-home.php) |
| IBKR live US stock quotes ("US Securities Snapshot and Futures Value Bundle") | Checking an order's price against a live quote | USD 10.00. Free in a month with USD 30 of commissions | [Market data](https://www.interactivebrokers.ie/en/pricing/market-data-pricing.php) |
| IBKR live US option quotes ("OPRA Top of Book") | Live options | USD 1.50. Free in a month with USD 20 of commissions | [Market data](https://www.interactivebrokers.ie/en/pricing/market-data-pricing.php) |
| eToro account and its prices | Stocks at eToro | Free. Each order has a fee, see below | [eToro fees](https://www.etoro.com/trading/fees/) |
| Your own PC | Running Stonks at home | The power it uses | |
| A small rented server | Running Stonks in the cloud | From about EUR 5.50 to 6, see [Recommended sizes](#recommended-sizes) | [Hetzner cloud](https://www.hetzner.com/cloud/) |

Added up, at home and with no commission discount:

| Setup | A month |
|---|---|
| No broker, daily prices from the free source | 0 |
| eToro stocks, EODHD All-in-one | USD 99.99 |
| IBKR stocks, EODHD All-in-one | USD 109.99 |
| IBKR stocks and options, EODHD All-in-one | USD 111.49 |
| IBKR stocks and options and eToro stocks, EODHD All-in-one | USD 111.49 |

- **Live stock quotes at IBKR are optional.** Without them IBKR sends late prices. Stonks marks them as delayed, never counts them as live, and allows a smaller price gap on the order.
- **Live options need the option quotes.** Stonks never prices a live option order from a late quote.
- **The IBKR prices are for a private person.** IBKR also wants at least USD 500 in the account, on top of the fees, before it turns a subscription on. A quote for a market outside the US is a separate subscription.
- **Options history is extra.** EODHD sells US options data as a separate subscription. Only option research needs it, see [options](design/options.md).
- **Coins are not in the table.** Stonks cannot place an order at a crypto exchange yet.

Fees per order come on top and depend on how much you trade:

- IBKR, US stocks, tiered: USD 0.0035 a share, at least USD 0.35 an order. Euro area stocks, tiered: 0.05% of the trade, at least EUR 1.25 an order. Exchange and clearing fees are extra.
- eToro, stocks: USD 1 or 2 to open and again to close, by country and exchange. Taking money out of a USD account costs USD 5, and changing currency costs extra.

## Limits

- **DuckDB has one writer.** Only the API process opens the lake read-write. Ingests and data fetches share one lane and run one at a time. A short lake write from a request waits up to 60 s for that lane and then answers 503 `lake_busy` with `Retry-After`. The in-app backfill gives the lane up after each batch, so a queued ingest starts after one batch. Other processes read copies: the lab worker reads a snapshot, and CLI writes go through the API. More API processes would need a different lake, so grow the VM before adding processes.
- **SQLite in WAL mode** has one writer at a time and many readers. Writes wait up to 10 s for the lock. A wait that runs out is logged as `state.lock_timeout` with the statement and thread, and the API answers 503 `state_busy` with `Retry-After`. That is plenty for 20 traders, but the state DB must sit on a local disk, so the `lab-worker` service runs on the same host as the API. A worker on another machine pulls jobs through the API instead ([deploy.md](deploy.md#a-worker-on-another-machine)).
- **One API process.** `stonks serve` runs one process with a small job pool. Heavy reads from many clients at once queue behind each other. Measure with `tools.load_target --people 40 --rps 80` before you grow past 20 traders.
- **The EODHD plan.** The free tier gives end-of-day prices only, for one year, with a small daily call limit. A paid end-of-day plan (about 20 USD a month) covers daily prices for a few thousand tickers. Fundamentals need a more expensive plan (about 60 to 100 USD a month), and each fundamentals call counts as several calls. Check the current plan page.
- **Disk alerts.** `deploy/monitor/check-host.sh` warns when the disk passes 80 % (roadmap 14.6).
