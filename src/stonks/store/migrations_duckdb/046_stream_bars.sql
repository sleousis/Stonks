-- Bars built from the live stream that the vendor's final bars have not
-- replaced yet (REQ-LEAD-LIVE-11). One row per streamed bar in `bars`:
-- `coverage` says what its volume covers: `full` the whole market, `venue`
-- one venue only (EODHD's US feed is Cboe EDGX), `none` no volume at all
-- (bars built from quotes). Any other writer of the same bar removes the
-- row, so a bar without one is final (`store/stream_bars.py`).
CREATE TABLE stream_bars (
    ticker     VARCHAR   NOT NULL,
    interval   VARCHAR   NOT NULL,
    timestamp  TIMESTAMP NOT NULL,
    coverage   VARCHAR   NOT NULL CHECK (coverage IN ('full', 'venue', 'none')),
    written_at TIMESTAMP NOT NULL,
    PRIMARY KEY (ticker, interval, timestamp)
);
