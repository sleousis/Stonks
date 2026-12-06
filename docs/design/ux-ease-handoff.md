# Stonks console: fewer steps for the daily moments

Stonks is a private research-to-live trading console for the owner and invited traders, used on desktop and often on a phone before the open. This change cuts taps and reading from four daily moments: approving orders, the pre-open check on Today, halts, and the words in errors and the lab form. Real-money safety stays as it is: every approval goes through the PAPER or LIVE ticket, a live run keeps brass and the code, Stop trading stays two taps from every page, and live resume keeps the typed phrase. No API, schema or migration changes.

## Contents

| Artifact | Path | What it holds |
|---|---|---|
| Product | ../../PRODUCT.md | Users, roles, the principles "real money is never ambiguous" and "safety before speed", phone rules |
| Design system | ../../DESIGN.md | Tokens, the PAPER and LIVE stamps, brass for real money only |
| Plan | ux-ease.md | Problem frame, targets with today's and target counts, navigation, flows 1 to 8 with phone wireframes, copy rules, change list, decision log |
| Vocabulary | vocabulary.md | One word per thing; the shell lane adds the new words here first |
| Glossary | ../../web/src/app/core/help/glossary.ts | The console's help words, kept in step with vocabulary.md |

## How the pieces fit

| Screen | Wireframe | Journey step | Change | States | Copy |
|---|---|---|---|---|---|
| Today | ux-ease.md, flow 1 | Answer "is it safe, and does anything wait for me" with no scroll | 1 | No halt; halt on picked portfolio; halt elsewhere (chip); no session today; scheduler stopped; viewer; setup partly done; waiting empty | Flow 1 bullets |
| Waiting block on Today | flow 1 and flow 2 | Approve a run where attention already is | 1 | One ticket (Approve only); run of N paper; run of N live (brass, LIVE, code); after approval | Flow 2 |
| Run ticket sheet | flow 2 | The confirmation every bulk approval passes through | 1 | Paper, code only when step-up expired; live, code every time | Flow 2 |
| Approvals | flow 2, text only | The full queue; states the code step only when it will happen | 9 | `mfa_fresh` true or false; card source: assistant, strategy, manual | Flow 2 |
| Phone bottom nav and More sheet | Navigation section, text only | Badge and tab target agree; any page in 2 taps | 2, 10 | Waiting more than 0 or 0; admin or not | Navigation table |
| Rail and halt banner | Navigation, Halt scope; flow 1 | Red only for halts that cover the picked portfolio | 3 | Covering halt; other-portfolio halt (1, 2+); below 640 px folded to 2 lines; scheduler chip for admins | Navigation, Copy rules plurals |
| Stop trading sheet | flow 3 | State every cost before the stop | 4 | Scope with waiting orders (count), without; every-portfolio scope; PAPER or LIVE | Flow 3 |
| Error toasts | Copy rules | Say what happened and what to do, with no status names or ids | 5 | Each status row; field errors; step-up closed | Copy rules table |
| Lab form | flow 4 | Start a first test by changing only strategy and tickers | 6 | First visit (defaults); return visit (remembered); Advanced open or closed | Flow 4, Copy rules lab table |
| Lab result | flow 4, Result panel | A failed verdict reads as failed first | 7 | Running; passed; failed; data job wrote rows or not; Quick or Full | Flow 4 |
| Approve and override dialogs, Follow panel | flow 5 | Approving a strategy names who starts following it | 8 | Gate passes; override; already following (409) | Flow 5 |
| Add person | flow 8, text only | Grant the right role on purpose | 11 | Default Trader; each role line | Copy rules role lines |

## Build lanes

Each lane writes a failing unit or e2e test first, runs the seeded stack on a free port with no visible windows, and never touches port 8001 or `C:\Git\Stonks\data`. The shell lane lands the vocabulary and glossary words first; the other lanes use only words already in them. Every lane runs its e2e at 390 x 844 with touch.

| Lane | Owns | Done when |
|---|---|---|
| shell | `shell/*`, `core/halts/*`, `core/http/api-error.ts`, `shared/ui/session-strip.ts`, `shared/ui/kill-sheet.ts`, `pages/admin-users/*`, vocabulary.md, glossary.ts, `tests/e2e/test_journeys_ux_shell.py`, label fixes in e2e files the other lanes do not own | The Orders tab opens Approvals while orders wait and the badge count matches; Stop is in the first viewport on every route and submits in 2 taps; a halt on another portfolio shows only the neutral chip; the kill sheet's waiting line follows the scope and shows for every-portfolio scope; no old nav word, HTTP status name, raw field name or `sub_`, `pf_`, `tk_` or hex id renders; a refused order toasts "This was not done"; no route is wider than 360 px; Add person preselects Trader with three role lines and one primary button |
| today-orders | `pages/home/*`, `pages/tickets/*` (with `ticket-actions.ts` holding the shared Approve all logic), `tests/e2e/test_journeys_ux_today.py`, the home, tickets, approvals and no-broker e2e journeys | Halt state, next trading run, waiting orders and last run result sit in the first 844 px with and without a halt; one order approves in 2 taps; a paper run of 3 approves in 3 taps or fewer, code counted; a live run shows LIVE, brass and the code; the next-run sentence names the stopped scheduler when it is stopped; viewers see no setup card and no Approve; the code line shows only with `mfa_fresh` false; each suggested card names its source |
| lab-strategies | `pages/lab/*`, `shared/lab-results/*`, `shared/governance.ts`, `pages/strategies/follow-panel.ts`, `pages/strategies/strategy-detail.page.*`, `tests/e2e/test_journeys_ux_lab.py`, the research, strategies and universes e2e journeys | A Quick run starts after changing only strategy and tickers; no PSR, MCPT or p-value renders outside Advanced; no element is explained only by `title`; a failed verdict leads and focus lands on its heading; the live region announces "Test started" and the verdict, never a percentage; approve then follow ends with "You follow it in Default, Paper." and no error; existing lab journeys pass with only the Advanced selector change |

## Left to the builder

- Visual design: color, type, spacing and motion, within DESIGN.md and the PAPER, LIVE and brass rules
- Technology: the existing Angular console; component and signal structure inside each lane's files
- The localStorage key names and shape for the remembered lab inputs and the Advanced open state
- How the kill sheet gets per-portfolio waiting counts from data the client already loads, with no API change

## Open questions

- None.
