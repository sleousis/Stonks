# Built-in ideas

Stonks ships 24 ideas from 7 families. Each idea is one strategy from the [catalog](README.md) with fixed settings and the names it trades, plus what a person needs to judge it:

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

## The build check

`uv run python -m tools.ideas_check` (and a unit test in every run) fails when a stored result:

- says pass while a test failed, so it hides a failure
- did not run every test of the preset
- ran at zero costs
- ran other settings than its idea (stale: run it again)
- belongs to no idea

A missing result is a warning, and an error with `--strict`. The release turns `--strict` on once the first full run is stored.
