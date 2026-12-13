# Open questions for the owner

On 2026-12-06 the owner answered all 158 earlier questions, and [decisions.md](decisions.md) records each answer with the requirement rows it changed.

A new open question goes into this file with the next free number in its area, and the PR that applies its answer moves it to [decisions.md](decisions.md).

## OPS: Operations (2)

From [ops.md](ops.md) section 10.

- OPS12. Who is the deputy, and should they get a new role that can only stop trading (the default in REQ-OPS-ABS-2), or be a second admin, which needs no new role but can also resume, change limits and manage people?
- OPS13. Should buys stop by themselves after 30 days without an admin sign-in (the default in REQ-OPS-ABS-5), or should Stonks only keep alerting?

## EXEC: Execution (1)

From [exec.md](exec.md) section 14.

- EXEC12. Must real-money portfolios use protective stops, or may a portfolio's owner go without them after accepting the risk in writing (the default in REQ-EXEC-DOWN-2)?

## DATA: Data (1)

From [data.md](data.md) section 16.

- DATA11. May Yahoo stand in for EODHD by default for the daily prices of real-money portfolios, or should those portfolios open nothing new until EODHD is back? Today the fallback is off, so they open nothing new (REQ-DATA-LOSS-2).

## CHAT: Assistant chat (1)

From [assistant-chat.md](assistant-chat.md).

- CHAT6. On the shared GPU, should requests run strictly first in, first out (the default in CHAT-MODEL-25: fair, but two people on different models can make it switch on every turn), or be grouped by the loaded model (fewer switches, but one person can wait behind several turns)?
