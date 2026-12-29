# Vibe-Trading

- Upstream: https://github.com/HKUDS/Vibe-Trading (MIT, Copyright (c) 2026 Vibe-Trading Contributors), commit 47e1b89f3c5428e65f332a5e3d38603f652bc783. `LICENSE` is its licence text, copied as it is.

| Stonks file | Upstream file | What changed |
|---|---|---|
| `src/stonks/sandbox/kernel.py` | `agent/src/paper/sandbox/_linux.py` | No program may be started, so the rules for the interpreter and the search for its loader are gone. The temp directory allows files and folders only. TCP ports and abstract sockets are refused where Landlock can. A path that cannot be opened is left refused instead of dropping the whole layer. Each layer reports for itself. |
| `src/stonks/sandbox/seccomp.py` | `agent/src/paper/sandbox/_seccomp.py` | Also refuses new processes, signals and debugging calls to other processes, their limits, new namespaces, `bpf`, `perf_event_open`, `userfaultfd` and every `socketpair`. `clone` may only start a thread. |
| `tests/unit/test_sandbox_kernel.py` | `agent/tests/test_paper_sandbox_seccomp.py` | The small interpreter that runs the filter, and the list of calls with their numbers. |
