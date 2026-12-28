-- REQ-DATA-ADJ-7: in whose shares the volume of a series' bars is counted
-- (core/corporate_actions.VolumeBasis). 'as_traded': every bar this source
-- wrote to the series holds the shares that traded that day, the one basis
-- the lake stores. NULL: not known, because the row or the series holds
-- bars from before the rule, or from a writer that says nothing. The daily volume
-- correction (`stonks ingest backfill run --phases daily_volume`) goes
-- through the series with a split that are still NULL.
-- two-way: only adds a column and fills it, and release 1.0.0 has no such table.
ALTER TABLE bar_series_writes ADD COLUMN volume_basis VARCHAR;

-- Known already: live bars are the trades themselves, EODHD never restates a
-- published intraday bar, and the Yahoo adapter always turned its bars back.
-- Nothing is claimed about daily bars, Yahoo's included: a rescale after a
-- split or dividend wrote the older bars of another source back under the
-- name of the one that topped the series up.
UPDATE bar_series_writes SET volume_basis = 'as_traded'
 WHERE source IN ('yahoo', 'stream', 'eodhd') AND interval IN ('1m', '5m', '15m', '30m', '1h');
