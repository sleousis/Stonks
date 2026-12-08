-- Owner data decisions of 2026-12-06 (docs/requirements/decisions.md).
--
-- DATA7, REQ-DATA-ADJ-4: why a name delisted, so a backtest settles it by
-- its reason. delisting_reason is 'merger', 'bankruptcy' or 'other'
-- (normalized at the adapter or set by an admin); delisting_price is the
-- deal price per share of a cash merger, when known.
ALTER TABLE instruments ADD COLUMN delisting_reason VARCHAR;
ALTER TABLE instruments ADD COLUMN delisting_price DOUBLE;

-- DATA4, REQ-DATA-PIT-7: the bar revision log. When a later ingest changes
-- a stored bar's open, high, low, close or volume by more than the
-- tolerance (store/bar_revisions.py), the values it replaced are kept here
-- with when Stonks saw the change (known_at, naive UTC), the ingest run and
-- the source. adj_close is left out on purpose: a split or dividend moves
-- every past adj_close, which is an adjustment, not a correction.
CREATE TABLE bar_revisions (
    ticker      VARCHAR   NOT NULL,
    timestamp   TIMESTAMP NOT NULL,
    interval    VARCHAR   NOT NULL,
    open        DOUBLE,
    high        DOUBLE,
    low         DOUBLE,
    close       DOUBLE,
    volume      BIGINT,
    new_open    DOUBLE,
    new_high    DOUBLE,
    new_low     DOUBLE,
    new_close   DOUBLE,
    new_volume  BIGINT,
    known_at    TIMESTAMP NOT NULL,
    run_id      INTEGER,
    source      VARCHAR
);
CREATE INDEX bar_revisions_series ON bar_revisions (ticker, interval, timestamp);

-- DATA3, REQ-DATA-QUAL-12: an admin may release a quarantined bar into the
-- bar store. The row stays (it is an audit trail) and records who released
-- it, when and why; the state audit_log gets a row too.
ALTER TABLE quarantined_bars ADD COLUMN released_at TIMESTAMP;
ALTER TABLE quarantined_bars ADD COLUMN released_by VARCHAR;
ALTER TABLE quarantined_bars ADD COLUMN release_reason VARCHAR;
