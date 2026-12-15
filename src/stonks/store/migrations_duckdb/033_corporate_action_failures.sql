-- Tickers whose last fetch of splits and dividends failed (REQ-DATA-ADJ-6).
--
-- The daily price run rescales older bars when the vendor moved its
-- adjustment basis. On a day the splits and dividends of a ticker could not
-- be fetched, that move cannot be checked against them, so the rescale waits.
-- A good fetch deletes the row. failed_at is naive UTC.
CREATE TABLE corporate_action_failures (
    ticker    VARCHAR   PRIMARY KEY,
    failed_at TIMESTAMP NOT NULL,
    error     VARCHAR   NOT NULL
);
