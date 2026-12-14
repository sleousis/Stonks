# Open questions for the owner

On 2026-12-06 the owner answered all 158 earlier questions, and [decisions.md](decisions.md) records each answer with the requirement rows it changed.

A new open question goes into this file with the next free number in its area, and the PR that applies its answer moves it to [decisions.md](decisions.md).

## CHAT: Assistant chat (1)

From [assistant-chat.md](assistant-chat.md).

- CHAT6. On the shared GPU, should requests run strictly first in, first out (the default in CHAT-MODEL-25: fair, but two people on different models can make it switch on every turn), or be grouped by the loaded model (fewer switches, but one person can wait behind several turns)?

## LEAD: Beyond the competitors (8)

From [lead.md](lead.md) and [beyond-competitors.md](../design/beyond-competitors.md), most important first. Stage 0 and the paper part of stage 2 wait for none of them.

- LEAD1. **What should the first real-money portfolio trade, with how much, and in which account?** An EU retail account cannot buy US funds, orders go out in one window before New York opens, and the broker account also holds your own trades. Recommendation: a strategy on single US stocks, because it works with today's window. Use an amount you can lose in full that keeps yearly costs under 1%. Use a separate account if Interactive Brokers Ireland offers one free of charge (not confirmed). If you prefer European funds, REQ-LEAD-START-5 becomes a must.
- LEAD2. **May a person publish their own results?** This would change the out-of-scope line in [books.md](books.md) that every book stays private, and add a second public thing beside the status page (S8). Recommendation: yes, only by the person's own choice, in percentages, without tickers or amounts, after a legal check, and at a neutral address rather than one that carries your account name. Ask the data vendor in writing before an index line is shown. Declaring and sealing a record do not wait for this answer.
- LEAD3. **What may people outside the family do with the code?** [LICENSE](../../LICENSE) lets them read it and nothing more, so nobody may try Stonks without your written permission. Recommendation: a short licence for personal, non-commercial use with no resale and no promise of support. Until then invite no testers.
- LEAD4. **How should a monthly plan on a fixed mix reach real money?** Three parts. (a) Must it pass lab tests? Recommendation: no, since it claims no edge, but keep the paper days, the live stages and the account checks. (b) May one broad fund be the whole mix, although a cap limits each ticker? Recommendation: yes, for funds whose holdings Stonks can look through, confirmed once by the trader. This loosens a limit, for these plans only. (c) Should the drawdown halt stop plan buys? Recommendation: yes for now, explained on the plan page, and look at it again after 6 months.
- LEAD5. **May this install have a library of members' strategies, ordered by evidence?** It would change the lines in [ux.md](ux.md) (social features, leaderboards between people) and [flow.md](flow.md) (public galleries and rankings of flows). Recommendation: yes, inside this install only, ranking strategies and never people. S3 already allows sharing, and each strategy on trial is already visible to everyone.
- LEAD6. **Which new markets and routes are allowed?** The line in [exec.md](exec.md) rules out a second live broker, crypto at Interactive Brokers and futures. eToro has in practice already passed the first. Recommendation: allow crypto exchanges now, with Kraken first (EU licence, bots allowed, stops at the exchange, 0.80% for a small market order) and the free CCXT library. Then Bitvavo if it agrees in writing, then coins at Interactive Brokers. Decide on Saxo after its fees are known. Allow futures for research and paper only.
- LEAD7. **Who may see live prices, and who may start them?** The data vendor's personal terms bar sharing access and do not mention family, so this would narrow S4 for live prices. It would also change REQ-ADV-STREAM-1, REQ-ADV-PROC-1 and ADV11, where an admin switches streaming and the engine on. Recommendation: ask the vendor in writing. Until it answers, show its live prices to the holder of the key only, and let others use their own broker login. Turn prices on by default for the screen and alerts, and let each trader start an intraday paper portfolio alone. The admin keeps the switch that turns it all off.
- LEAD8. **May rank tests use up to 5,000 names?** LAB8 stops a run at 1,000 tickers, and ranking the whole US market needs about 3,000 to 5,000. Recommendation: yes, for rank tests and ranking backtests on daily bars, as a queued job that waits for free memory. Keep 1,000 for everything else.
