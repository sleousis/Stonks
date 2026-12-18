# Qlib

- Upstream: https://github.com/microsoft/qlib (MIT, Copyright (c) Microsoft Corporation). Licence checked at commit 8a165037314818e6d6b93dc165841e5582063a74.
- What came from it: the Alpha158 feature list of the `Alpha158` handler (`qlib/contrib/data/handler.py` and `qlib/contrib/data/loader.py`), translated into Stonks factor expressions.

| Stonks file | What changed |
|---|---|
| `src/stonks/factors/library/alpha158.py` | No `VWAP0` and no `VOLUME0`, `CORR` on `Log($volume)`, and a next-open label. The module docstring lists each change. |
