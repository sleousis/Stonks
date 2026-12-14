# Open questions for the owner

On 2026-12-06 the owner answered all 158 earlier questions, and [decisions.md](decisions.md) records each answer with the requirement rows it changed.

A new open question goes into this file with the next free number in its area, and the PR that applies its answer moves it to [decisions.md](decisions.md).

## CHAT: Assistant chat (1)

From [assistant-chat.md](assistant-chat.md).

- CHAT6. On the shared GPU, should requests run strictly first in, first out (the default in CHAT-MODEL-25: fair, but two people on different models can make it switch on every turn), or be grouped by the loaded model (fewer switches, but one person can wait behind several turns)?

## FLOW: Visual strategy building (1)

From [flow.md](flow.md) and [visual-studio.md](../design/visual-studio.md).

- FLOW18. May a trader open the lockbox (the last year, kept aside) of their own strategy, once, without an admin? Your decision LAB2 says only an admin may open it, with a reason. Claude recommends yes: it is the trader's own test, and real money is already their own responsibility (S10). The risk: a trader with 20 strategies could open the same year 20 times and keep the best. So the dialog says how often they opened those months, and from the third time the result says "No longer a clean check". Until you answer, LAB2 holds and only an admin sees the button (REQ-FLOW-HONEST-8). A yes adds a trader permission, and a no changes nothing.
