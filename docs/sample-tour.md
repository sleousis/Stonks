# The sample tour

The sample tour is a read-only look at the main pages of Stonks with made-up data. It is a folder of plain HTML files, so a person can see what Stonks shows without an account, a sign-in or a running install (REQ-LEAD-TRY-4).

## Build it

```bash
uv run python -m stonks.tour build --out tour
```

The folder must be new or empty. It gets four pages in English (`index.html`, `portfolio.html`, `strategies.html`, `lab.html`), the same four in Greek under `el/`, and the brand fonts with their licences under `fonts/`. Open `index.html` in a browser, or copy the folder to any static host. `--as-of YYYY-MM-DD` picks the sample day. The default is fixed, so two builds match byte for byte.

## What is in it

| Page | Shows |
|---|---|
| Today | One sample trading day in order, with the portfolio's value at the top |
| Portfolio | A paper portfolio of five made-up companies, its value over the year and its holdings |
| Strategies | Three made-up strategies at different steps: approved, on trial and retired |
| Lab | One lab result with a failed test and the verdict it leads to |

The portfolio comes from the same synthetic prices as the demo portfolio in the console (`src/stonks/accounts/demo.py`). Every ticker ends in `.DEMO`.

## Why it cannot reach an install

- Every page carries the Sample data stamp and says that nothing on it is real.
- The pages have no script, no form and no link to a server. Every link is relative and stays inside the folder.
- Each page sets a Content Security Policy of `default-src 'none'`, so the browser refuses any connection the page tries.
- `tests/unit/test_tour_static.py` checks all of this on every change.

## Putting it online

Building writes files only. Nothing in Stonks uploads them. Stonks itself stays private (decision S8), and running it still needs the owner's written permission (decision LEAD3 in [decisions.md](requirements/decisions.md)). Whether to put the tour on a public host is the owner's choice, and nobody has made it yet.
