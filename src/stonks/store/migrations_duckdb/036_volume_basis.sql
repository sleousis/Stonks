-- REQ-DATA-ADJ-7: in whose shares the volume of a series' bars is counted
-- (core/corporate_actions.VolumeBasis). 'as_traded': every bar this source
-- wrote to the series holds the shares that traded that day, the one basis
-- the lake stores. NULL: not known, because the row or the series holds
-- bars from before the rule, or from a writer that says nothing. The daily volume
-- correction (`stonks ingest backfill run --phases daily_volume`) goes
-- through the series with a split that are still NULL.
ALTER TABLE bar_series_writes ADD COLUMN volume_basis VARCHAR;

-- Known already: Yahoo bars were always turned back to as traded by their
-- adapter, live bars are the trades themselves, and EODHD never restates a
-- published intraday bar.
UPDATE bar_series_writes SET volume_basis = 'as_traded'
 WHERE source IN ('yahoo', 'stream')
    OR (source = 'eodhd' AND interval IN ('1m', '5m', '1h'));
