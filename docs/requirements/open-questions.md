# Open questions for the owner

On 2026-12-06 the owner answered all 158 earlier questions, and [decisions.md](decisions.md) records each answer with the requirement rows it changed.

A new open question goes into this file with the next free number in its area, and the PR that applies its answer moves it to [decisions.md](decisions.md).

## CHAT: Assistant chat (2)

From [assistant-chat.md](assistant-chat.md).

- CHAT7. In an answer that uses only one currency, should a money figure with no currency label be flagged? CHAT-MEM-10 says every money figure shows its currency. CHAT-GRND-18 flags a missing label only when the answer mixes currencies, and leaves a one-currency answer verified on purpose. Recommendation: keep the current rule, since the turn context already names the base currency and the model is told to label every figure. Saying yes would flag many plain answers. CHAT-MEM-10 stays partial until you answer.
- CHAT8. **May an admin still change the model server address and the default model in the console?** CHAT-SAFE-17 says the model base_url and name must not be editable through console settings overrides, because a changed address sends every chat to another server. Since #114 an admin can change both in Settings, with a fresh second factor and a reason, the change is audited, and a server outside this network waits for an admin's acceptance before any chat runs. Recommendation: keep the default model editable, since it only picks among the models the server already has, and move the server address back to the TOML and the environment, so a stolen admin session cannot point the chat at another server. Until you answer, both stay editable and CHAT-SAFE-17 stays partial.

## LEAD: What still needs a person

The ten questions of [lead.md](lead.md) and [beyond-competitors.md](../design/beyond-competitors.md) were answered by Claude at the owner's request on 2026-12-22, and [decisions.md](decisions.md#ten-open-questions-answered-by-claude) records them. The owner can change any of them. Only a person can do these steps. The code can be built without them, except the Saxo route.

- **The first real-money portfolio.** Its trader chooses the amount and the broker account at go-live (LEAD1).
- **A legal check.** A qualified person does it and it is recorded before anything is published (LEAD2, LEAD29, REQ-LEAD-PUB-10).
- **The data vendor's written agreement.** The holder of the data plan asks for it. Until it is recorded, only that person sees the vendor's data, and no published page shows an index line (LEAD2, LEAD25).
- **The test licence.** A lawyer reads the text, and the copyright holder signs it with each tester (LEAD28, REQ-LEAD-TRY-3).
- **An account at Kraken.** The 30 days with real orders need it (LEAD6, REQ-LEAD-COIN-19).
- **Saxo's fees and fractions.** Someone with an account there reads the exact rates when Saxo is looked at again (LEAD27, REQ-LEAD-BRK-11).
