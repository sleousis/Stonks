# Rented machines

Renting a computer for one large lab run (REQ-LEAD-RENT-1 to -4). **It cannot rent anything today.** The rules and the money checks are built and tested with a fake provider. No real provider ships, and no page or command calls it.

## The rules

- Off by default: `[lab.rented] enabled = false`, `provider = ""`.
- A quote shows the time at home, the time and price on each machine, and the money left this month. Nothing is rented without a yes for that run. A new price needs a new yes.
- At most 20 EUR a calendar month and 5 EUR a run, tax included (`month_cap_eur`, `run_cap_eur`). Every hour a machine may live is held before it starts, and a started hour counts as a whole one.
- A machine deletes itself at its deadline, whether or not the home PC is on. The run is told to stop at least 10 minutes before, so it can hand in the trials it finished.
- A check every 15 minutes deletes any machine Stonks started and no longer tracks. It works with renting switched off too.
- A machine gets the run and the bars it needs, and a token that ends with the run. It never gets people, portfolios, broker sign-ins or the data key.

## Where it lives

| Part | File in `src/stonks/lab/rented/` |
|---|---|
| Quote, yes, start, end, sweep | `desk.py` |
| Hours and euros | `budget.py` |
| The seam a provider implements | `provider.py`, one module each in `providers/` |
| What is sent | `cargo.py` |
| Rentals, state migration 179 | `store.py` |

## Before a real machine

1. The owner picks a provider, opens the account and checks that the data vendor's terms allow the bars on a rented server.
2. Write its module in `providers/`. Deleting itself is the hard part: most providers bill a machine that is off.
3. Join the desk to the lab queue: send what `cargo.py` builds and nothing else, issue a token for one run, and wire `stop_run` to the job's cancel.
4. Add the 15 minute entry to the scheduler and the quote to the lab page.
5. Run the drill on the real provider: start a machine, cut the home connection, and check that nothing is left billing.
