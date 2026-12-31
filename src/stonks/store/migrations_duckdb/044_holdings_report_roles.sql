-- What a 13F holdings report does to its quarter, from its cover page.
--
-- report_role: 'original', 'restatement' (takes the place of the quarter's
-- earlier reports), 'new_holdings' (added to them) or 'unspecified' (an
-- amendment that does not say which). amendment_number: the order of a
-- manager's amendments for one quarter. Both are NULL for reports stored
-- before this migration, until they are read again
-- (`stonks ingest edgar --kinds holdings`, docs/edgar.md). Nothing is
-- rewritten here. src/stonks/store/holdings_reports.py applies them.
ALTER TABLE institutional_holdings ADD COLUMN report_role VARCHAR;
ALTER TABLE institutional_holdings ADD COLUMN amendment_number INTEGER;
