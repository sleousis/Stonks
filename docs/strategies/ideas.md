# Built-in ideas

Stonks ships 24 ideas from 7 families, plus a European version of each idea that trades US funds. Each idea is one strategy from the [catalog](README.md) with fixed settings and the names it trades, plus what a person needs to judge it:

- the hypothesis, from the strategy's own card (P1)
- a named source, the people who first described it
- the market in which it fails

The ideas live in `src/stonks/ideas/builtin.toml`. Adding one is one more table there. They are listed by family and never by result.

## Stored results

Each idea keeps one stored result: the full `promotion` robustness preset at real costs (`realistic`), with its hypothesis recorded first and nothing registered. Results are JSON files under `src/stonks/ideas/results/`, so they ship and are reviewed with the code.

How an idea stands comes from the tests in its result, never from a stored flag:

| Standing | When |
|---|---|
| No result yet | No stored result |
| Held up | Every test that judged it passed |
| Did not hold up | A test failed, or no test judged it. The failed tests are named in words |

An idea that did not hold up stays in the list (P2, P3).

```bash
uv run stonks ideas list                  # every idea, its source, where it fails and how it stands
uv run stonks ideas run --start 2015-01-01 --end 2024-12-31 --lake COPY.duckdb [--ids a,b]
uv run stonks ideas check [--strict]      # the build check
```

`run` needs a lake no other process writes. While the app holds the live lake, give `--lake` a copy, such as one `stonks backup backup` made. Ideas on `sp500` need that stored universe ([universes](../universes.md)). A window into the lockbox is refused. One idea that cannot run is reported and the rest go on.

## European versions

An EU or UK retail person may not buy a US fund, because it has no key information document (PRIIPs). So each idea that trades US funds has a second version, `<id>_eu`, with funds listed on Xetra and domiciled in the EEA (REQ-LEAD-IDEA-4). The swaps are the `[eu_funds]` table of `builtin.toml`. The strategy's own default funds are swapped too, such as the four funds of `dual_momentum`. An idea that trades a US fund with no swap is refused when the file loads.

| US fund | European fund | Where it differs |
|---|---|---|
| SPY | SXR8 (iShares Core S&P 500) | |
| QQQ | SXRV (iShares Nasdaq 100) | |
| IWM | ZPRR (SPDR Russell 2000) | |
| EFA | EXSA (iShares STOXX Europe 600) | Europe only, without Japan and the Pacific |
| EEM | IS3N (iShares Core MSCI EM IMI) | |
| TLT | IS04 (iShares $ Treasury Bond 20+yr) | |
| IEF | SXRM (iShares $ Treasury Bond 7-10yr) | |
| GLD | 4GLD (Xetra-Gold) | A bond backed by gold, not a fund |
| VNQ | IQQ6 (iShares Developed Markets Property Yield) | Property of all developed markets |
| XLE | QDVF (iShares S&P 500 Energy Sector) | |
| BIL | XEON (Xtrackers EUR Overnight Rate Swap) | Euro cash, not US Treasury bills |
| AGG | EUNA (iShares Core Global Aggregate Bond EUR Hedged) | World bonds, listed since 2017 |

A European version needs its own stored result, and some of these funds have a shorter history than the US ones. A person whose jurisdiction is the EU or the UK (Cyprus counts as the EU) is offered the European version first:

```bash
uv run stonks ideas list --jurisdiction eu
uv run stonks ideas list --user eva@example.com    # the jurisdiction from their own portfolios' tax settings
```

## Checked again every month

Each idea with a stored result runs again on current data about once a month (REQ-LEAD-IDEA-3). The window is as long as the stored one and ends the day before the lockbox. The run is compared with the stored result. When a test now passes or fails, or a result such as a Sharpe ratio, a probability, a yearly return or a fall moved by more than `[lab.verify] tolerance`, the check says so in words and an alert goes out. Counts of trials and bars, amounts of money and error bands move with every check, so they are not compared. Each check is a row of `idea_checks`, and `stonks ideas list` shows the date of the newest one and what changed.

The weekly `ideas_recheck` job runs the ideas that are due, at most 10 in a run and the longest unchecked first, so one run fits the scheduler's time limit. An idea that could not run is tried again the next week. Run it now with `uv run stonks schedule run-now ideas_recheck`, or queue it with `POST /api/ideas/recheck`. `GET /api/ideas/checks` lists the newest check of each idea. An idea with no stored result is not run, because there is nothing to compare it with.

## The build check

`uv run python -m tools.ideas_check` (and a unit test in every run) fails when a stored result:

- says pass while a test failed, so it hides a failure
- did not run every test of the preset
- ran at zero costs
- ran other settings than its idea (stale: run it again)
- belongs to no idea

A missing result is a warning, and an error with `--strict`. The release turns `--strict` on once the first full run is stored.
