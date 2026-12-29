---
version: 1
slug: "web-src-app-pages-insights-together-together-page-ts"
primary_target: "web/src/app/pages/insights/together/together.page.ts"
related_targets: []
---

## Scope

The Insights page "What moves together": `/insights/together`. Mode: Operate. The visitor is a trader who holds 5 to 30 names, or follows a list, and wants to know whether that is one bet or many. The tasks are reading who carries the risk, reading which names move alike, and trying a basket before buying it. It reads the portfolio picked in the session rail, one of the person's watchlists, or names typed in.

Better than the rival page, which takes typed codes only and draws one coloured grid: ours starts from what the person really holds with the cash in it, converts each currency with the rate of each day, splits funds into companies, groups what acts like one, puts the share of the risk next to the share of the money, shows the 95% range of each pair, says which names have no figure and why, and compares a basket before and after.

## Direction contract

THESIS: You do not own fourteen holdings, you own four bets. The page refuses the category default of a coloured grid with names on two sides: the first thing is the ledger of what acts like one, with money and risk pulling in opposite directions from one spine.

OWN-WORLD: The console's binding world. Flat ruled sections on the cool grey ground, 2px ink rules, hairline rows, Martian Mono figures. Ink carries the data: risk in solid ink, money in the control grey, likeness in ink tints. Violet marks only names that move opposite. No brass, no red or green, cobalt only for controls and the open pair.

STORY: The visitor reads one sentence ("Your 14 holdings act like 4.2 independent bets"), sees which group carries most of the risk with how much of the money, checks a pair and how sure that figure is, then tries a name and reads what it would change. Nothing is ordered from here and nothing is advised.

FIRST VIEWPORT: Page header with the sentence, the Insights tabs, one row of controls (what to read, how far back), then a summary strip led by the split-flap count of independent bets, then the ledger: names on the left, money growing left and risk growing right from a centre spine, names that act like one under a shared line with their sum. On phones each row stacks its two bars on one scale.

FORM: Groups first, position 3 of the ordered list, seed:838a57f8f630d4d1. Signature: the ledger's spine, and a likeness triangle whose steps are the names themselves, with an ink outline round each group. On phones the list of closest pairs takes the triangle's place.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
