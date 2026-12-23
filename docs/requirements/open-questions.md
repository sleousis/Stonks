# Open questions for the owner

On 2026-12-06 the owner answered all 158 earlier questions, and [decisions.md](decisions.md) records each answer with the requirement rows it changed.

A new open question goes into this file with the next free number in its area, and the PR that applies its answer moves it to [decisions.md](decisions.md).

## CHAT: Assistant chat (1)

From [assistant-chat.md](assistant-chat.md).

- CHAT6. On the shared GPU, should requests run strictly first in, first out (the default in CHAT-MODEL-25: fair, but two people on different models can make it switch on every turn), or be grouped by the loaded model (fewer switches, but one person can wait behind several turns)?

## LEAD: What still needs a person

The ten questions of [lead.md](lead.md) and [beyond-competitors.md](../design/beyond-competitors.md) were answered by Claude at the owner's request on 2026-12-22, and [decisions.md](decisions.md#ten-open-questions-answered-by-claude) records them. The owner can change any of them. Only a person can do these steps. The code can be built without them, except the Bitvavo and Saxo routes.

- **The first real-money portfolio.** Its trader chooses the amount and the broker account at go-live (LEAD1).
- **A legal check.** It is done and recorded before anything is published (LEAD2, REQ-LEAD-PUB-10).
- **The data vendor's written agreement.** Until it is recorded, no published page shows an index line and only the holder of the data key sees the vendor's live prices (LEAD2, LEAD7).
- **A licence.** The owner decides on one before anyone outside the family tries Stonks (LEAD3, REQ-LEAD-TRY-3).
- **An account at Kraken.** The 30 days with real orders need it (LEAD6, REQ-LEAD-COIN-19).
- **Bitvavo's written answer.** It must allow a self-hosted app that supports several exchanges (LEAD6, REQ-LEAD-COIN-20).
- **Saxo's fees, custody cost and terms.** They decide whether Saxo is added (LEAD6, REQ-LEAD-BRK-11).
