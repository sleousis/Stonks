-- The bar series index (store/bar_series.py). Whole-store summaries such
-- as the market coverage page read it, so they never list every file of
-- the Parquet bar store (millions on a full lake).
--
-- bar_partitions: one row per Parquet partition (ticker, interval, year)
-- with its first and last bar (naive UTC) and row count. A write replaces
-- the rows of the partitions it rewrote, reading only those files.
-- bar_series: the same summed per series (ticker, interval), refreshed
-- from bar_partitions in the same transaction.
--
-- Both mirror the Parquet store only. A lake whose bars sit in the DuckDB
-- table reads the table instead and leaves them empty.
--
-- The lake_settings row 'bar_series_index' = 'ready' says they are
-- complete. This migration fills nothing, because reading a full Parquet
-- store takes long: a store that already holds bars is indexed once by
-- `python -m stonks.store.bars_migrate --rebuild-index`. Until then the
-- summaries read the bars themselves, as before.
CREATE TABLE bar_partitions (
    ticker      VARCHAR NOT NULL,
    interval    VARCHAR NOT NULL,
    year        INTEGER NOT NULL,
    first_bar   TIMESTAMP NOT NULL,
    last_bar    TIMESTAMP NOT NULL,
    rows        BIGINT NOT NULL,
    updated_at  TIMESTAMP NOT NULL,
    PRIMARY KEY (ticker, interval, year)
);

CREATE TABLE bar_series (
    ticker      VARCHAR NOT NULL,
    interval    VARCHAR NOT NULL,
    first_bar   TIMESTAMP NOT NULL,
    last_bar    TIMESTAMP NOT NULL,
    rows        BIGINT NOT NULL,
    updated_at  TIMESTAMP NOT NULL,
    PRIMARY KEY (ticker, interval)
);
