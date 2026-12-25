"""The public engine benchmark (REQ-LEAD-SPEED-1 to -3).

Runs the same three cases in Stonks, NautilusTrader and LEAN on the same
seeded bars and writes time, bars per second, peak memory, versions and
the machine, with a verdict per case (``compare.py``). No network: the
bars are generated from :data:`cases.SEED`.

    uv run python -m tools.engine_bench run                 # every case, every engine
    uv run python -m tools.engine_bench run --cases daily_ma --scale 0.05
    uv run python -m tools.engine_bench run --engines stonks --out result.json

A full run (scale 1, every case and engine) writes
``docs/benchmarks/results/engines-<date>.json``. A scaled run is a quick
look and is never published. docs/benchmarks/engines.md explains the
cases, the rule and how to read the results.
"""
