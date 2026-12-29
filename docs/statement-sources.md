# Adding a paid statement source

Stonks reads company statements from the SEC and from the owner's data plan. No other purchase is planned. If one is ever considered, it needs a written comparison first (REQ-LEAD-HIST-15).

1. Ask the vendor for a sample of at least 100 companies over 10 years, as a CSV with `ticker`, `frequency` (`Q` or `A`), `period_end`, `line_item`, `value` and `known_on` (the day the value was first known, may be empty).
2. Read the price and the licence yourself. The question is whether one family's install may use the data.
3. Compare:

```bash
uv run stonks audit source-compare sample.csv --source-id acme --price 600 --currency EUR --per year \
  --family-install allowed --licence "One household may read it on its own server." \
  --read-in "https://example.com/terms" --json acme.json
```

It prints the values only the new source has, the stored values it would date, the values it lacks, how often it and the present vendor agree with the first filing, the price and the licence. It exits 1 when the record is not enough: fewer than 100 companies, fewer than 10 years, or a licence that does not clearly allow a family install.

4. Keep the file as `src/stonks/ingest/sources/comparisons/<source id>.json`. It holds counts and terms, never the vendor's values.
5. Add the source as one module in `src/stonks/ingest/sources/` with `statement_terms = "paid"` and one line in `registry.py`. It fills the same tables, so no reader changes.

A source marked `paid` without a complete record is refused when it is built.
