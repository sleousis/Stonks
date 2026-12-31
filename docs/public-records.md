# Public records

A person can show a [sealed record](operations.md#declared-and-sealed-records) of their own portfolio to anyone, as plain files on a host apart from Stonks. This is off in every install. Turning it on takes an admin, and publishing a record takes its owner.

## What is public

| File | What it holds |
|---|---|
| `index.html`, `index.el.html` | One page in English and one in Greek. It asks no other host for anything. Its one small script shows the out of date sentence |
| `record.json` | The figures of the page |
| `entries.jsonl` | Every public entry of the chain, one per line |
| `timestamps.json` | The receipts of the outside timestamps |
| `check_record.py` | A script with which a stranger checks the record |

Beside the records, each person has one page of their own. It counts every record they declared in this install: running, stopped, below zero, never published and withdrawn. So nobody can show only the winner.

They hold the label the owner chose, percentages, dates, stages, counts and proofs. They never hold a name, an email, an amount of money, an account number, a ticker, a holding, an order or a strategy. `records/publish/privacy.py` builds the check: a list of the only keys a file may have, and a search for everything private the install knows about the owner. A file that fails is never published, and the message says what kind of thing was found and never repeats it.

No page shows a yearly rate before 12 months, and words that promise or urge are refused in both languages (`records/publish/wording.py`).

Paper sessions and real-money sessions are never joined into one figure. A page with real money counts from the first real-money session and says how many paper sessions came before.

## Turn publishing on (an admin, once)

1. **Get a legal check.** Ask someone who knows the law where you live whether you may show trading results in public. Record the answer under Settings, System, Public records, or in the shell:

   ```
   uv run stonks record publishing legal-check --date YYYY-MM-DD --passed --note "who, and where the answer is kept"
   ```

2. **Pick a host and a neutral address.** The address must not carry a person's or an account's name, so `NAME.github.io` is refused. Set both in the local config:

   ```toml
   [records.publish]
   host = "folder"
   folder = "/srv/public-records"            # a folder your web host serves or syncs
   base_url = "https://records.example.org"  # https, no name in it
   ```

   Stonks writes the files into the folder and stops there. Serving or copying the folder is your web host's work, so the page stays up while Stonks is off. The folder may not be the console's own.

3. **Turn on outside timestamps** for at least one record, on the Going live page.
4. **Turn the switch on** under Settings, System, Public records. It publishes nothing. `stonks record publishing show` names what is still missing.

A later legal check that does not pass closes publishing at once. Pages that are already public stay until their owner withdraws them, which works while publishing is closed.

**The index line.** No page shows a comparison index until the data vendor agreed in writing and an admin recorded it (`stonks record publishing data-agreement`, or the same card). The page names the index as people call it, never by its ticker. If the vendor takes the agreement back, record that and have each owner publish again or withdraw: a page already out keeps its line until then.

## Publish a record (its owner)

On Going live, under the sealed record: type a label, look at the exact files, tick that you looked, and confirm with your second factor. The publish call carries the hash of the files you saw. When they changed since, it is refused and you look again. Nobody else can do it: not an admin, not an API token, not the assistant and not the shell. `stonks record preview ID --label "..." --out FOLDER` writes the files for a look and publishes nothing.

## Kept up to date

The daily `record_updates` job writes each public record again once after each month end, whatever its result. It runs only while publishing is open, checks the files for anything private as the first time, and tries again the next day when the host fails. The page says when it was last updated. 35 days after that it says "Out of date since" by itself, also while Stonks is off.

## Check a record (anyone)

Download `check_record.py` from the public page and run it with the page's address. It needs Python 3.9 or newer and nothing else:

```
python check_record.py https://records.example.org/RECORD/
```

It says whether the chain is unbroken, whether every figure of the page follows from the sealed entries and whether the outside timestamps are real. For the timestamps it asks the timestamp service and a public block explorer, so those parts rely on them. `--offline` leaves them out. Exit code 0 means everything holds, 1 that something is wrong, 2 that something could not be checked. The money amounts, the fills and the returns worked out from them stay the owner's own word.

## Withdraw it

The owner can withdraw at any time, also while the switch is off. The page then keeps the label, the dates and the word Withdrawn. Copies others saved stay with them. When the owner's account is deleted, every public file of theirs goes too.

## Add a host

`PublicHost` in `src/stonks/records/publish/hosts/` is the seam: `put(folders)` replaces everything in the named folders, all of them or none. Register a new one with `register_host`. It never gets a record, only finished files.

## API

`GET /api/portfolios/{id}/records`, `PUT /api/records/{id}/timestamps`, `GET /api/records/{id}/public-files`, `POST /api/records/{id}/publish`, `POST /api/records/{id}/withdraw`, `POST /api/records/{id}/broker-months/not-mine`, `POST /api/health/public-records/run`, `GET /api/records/publishing`, `POST /api/records/publishing/checks` and `PUT /api/records/publishing/switch`. Each asks for sign-in. Publishing adds no route that answers without it.
