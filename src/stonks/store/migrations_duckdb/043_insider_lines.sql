-- One row per line of an ownership report.
--
-- The natural key had six parts (ticker, day, person, code, shares, report),
-- so several lots of one size in one report were stored as one row, the last
-- one. A line is now known by its report and its number in it. A source that
-- gives no line numbers is told apart by price and by the holding after the
-- trade as well.
--
-- accession_number: the report. line: the line's place in it, from 0.
-- form: the form type as filed ('4', or '4/A' for an amendment). NULL for
-- rows of a source without them, and for every row stored before this
-- migration.
--
-- Nothing is rewritten here, so this is quick on any lake. A row stored
-- before keeps its key until its report is read again: then the report's
-- lines take its place (lake.upsert_insider_transactions). The lots that
-- were never stored come back only that way
-- (`stonks ingest backfill run --phases insider_lines`, docs/edgar.md).
ALTER TABLE insider_transactions ADD COLUMN accession_number VARCHAR;
ALTER TABLE insider_transactions ADD COLUMN line INTEGER;
ALTER TABLE insider_transactions ADD COLUMN form VARCHAR;

-- The rows that gave way to the lines of their report, as they were stored.
CREATE TABLE insider_transactions_replaced (
    id                      INTEGER,
    ticker                  VARCHAR   NOT NULL,
    transaction_date        DATE      NOT NULL,
    filing_date             DATE,
    owner_name              VARCHAR,
    owner_cik               VARCHAR,
    owner_relation          VARCHAR,
    owner_title             VARCHAR,
    transaction_code        VARCHAR,
    acquired_disposed       VARCHAR,
    shares                  DOUBLE,
    price                   DOUBLE,
    value                   DOUBLE,
    post_transaction_amount DOUBLE,
    sec_link                VARCHAR,
    known_at                TIMESTAMP,
    natural_key             VARCHAR   NOT NULL,
    replaced_at             TIMESTAMP NOT NULL
);
