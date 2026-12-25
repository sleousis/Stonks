# Incident notes

After any incident that stopped trading or lost data, write a short note here within 7 days (REQ-OPS-XC-10). The note is blameless: it says what happened and what changes, never who is at fault.

## When a note is due

- Trading stopped when it should not have: a halt, a tick that failed or did not run, a broker that refused orders, the app down during market hours.
- Data was lost or wrong: a backup that could not be restored, rows that went missing, a restatement that leaked backward.
- A real-money order was late, doubled or sent when it should not have been.

A drill, a planned stop for an update and a halt that worked as designed need no note.

## How to file one

1. Copy [TEMPLATE.md](TEMPLATE.md) to `YYYY-MM-DD-short-name.md`, with the day the incident started.
2. Fill in the five sections in plain words. Leave out names, emails, account numbers and keys: the repository is public.
3. Open a pull request with the note. Each follow-up gets its own issue or requirement row, linked from the note.

`tests/unit/test_incident_notes.py` checks that every note has the five sections and a dated name, so a note cannot be filed half done.

## Notes

The yearly controls review ([operations.md](../operations.md#controls-review)) reads the notes of the year.
