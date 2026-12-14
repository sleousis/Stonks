# Open questions for the owner

On 2026-12-06 the owner answered all 158 earlier questions, and [decisions.md](decisions.md) records each answer with the requirement rows it changed.

A new open question goes into this file with the next free number in its area, and the PR that applies its answer moves it to [decisions.md](decisions.md).

## CHAT: Assistant chat (1)

From [assistant-chat.md](assistant-chat.md).

- CHAT6. On the shared GPU, should requests run strictly first in, first out (the default in CHAT-MODEL-25: fair, but two people on different models can make it switch on every turn), or be grouped by the loaded model (fewer switches, but one person can wait behind several turns)?
