# Vibe-Trading

- Upstream: https://github.com/HKUDS/Vibe-Trading (MIT, Copyright (c) 2026 Vibe-Trading Contributors), commit 47e1b89f3c5428e65f332a5e3d38603f652bc783. `LICENSE` is its licence text, copied as it is.

| Stonks file | Upstream file | What changed |
|---|---|---|
| `src/stonks/sandbox/kernel.py` | `agent/src/paper/sandbox/_linux.py` | No program may be started, so the rules for the interpreter and the search for its loader are gone. The temp directory allows files and folders only. TCP ports and abstract sockets are refused where Landlock can. A path that cannot be opened is left refused instead of dropping the whole layer. Each layer reports for itself. |
| `src/stonks/sandbox/seccomp.py` | `agent/src/paper/sandbox/_seccomp.py` | Also refuses new processes, signals and debugging calls to other processes, their limits, new namespaces, `bpf`, `perf_event_open`, `userfaultfd` and every `socketpair`. `clone` may only start a thread. |
| `tests/unit/test_sandbox_kernel.py` | `agent/tests/test_paper_sandbox_seccomp.py` | The small interpreter that runs the filter, and the list of calls with their numbers. |
| `src/stonks/ingest/filing_text.py` | `agent/src/tools/_sec_filing_text.py` | Reads the whole document once into passages instead of one page per question. A passage also carries its part (a quarterly report uses item numbers twice) and its number in its section. Lists the sections, keeps the signature block out of every section, reads a part and an item from one heading, and builds a link to the passage. |
| `src/stonks/store/holdings_reports.py` | `agent/src/tools/institutional_holdings_tool.py` | Only the rules for amended reports, applied to stored reports instead of fetched ones. New holdings filed before a restatement are replaced with the rest. |
| `src/stonks/ingest/sources/edgar.py` | `agent/src/tools/institutional_holdings_tool.py` | Only `report_role`, which reads what an amendment does from the cover page. |
| `tests/unit/test_filing_text.py` | `agent/tests/test_sec_filing_text.py` | Several cases, rewritten for our reader. |
