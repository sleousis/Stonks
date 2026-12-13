-- Where the lake's data came from, and who each ticker is.
--
-- REQ-DATA-STORE-13: which source and which ingest run wrote each bar
-- series (store/bar_writes.py). One row per (ticker, interval, source):
-- first_bar and last_bar are the first and last bar that source has
-- written, run_id its latest ingest run (NULL outside a run). The series'
-- last writer is the row with the newest written_at. Bars stored before
-- this migration have no row: nobody recorded their source.
CREATE TABLE bar_series_writes (
    ticker      VARCHAR   NOT NULL,
    interval    VARCHAR   NOT NULL,
    source      VARCHAR   NOT NULL,
    run_id      INTEGER,
    first_bar   TIMESTAMP NOT NULL,
    last_bar    TIMESTAMP NOT NULL,
    written_at  TIMESTAMP NOT NULL,
    PRIMARY KEY (ticker, interval, source)
);

-- REQ-DATA-GOV-7: one row per restore of this lake from a backup
-- (store/restore_marks.py), naive UTC. backup_at is when the backup was
-- taken, NULL when the copy does not say. Lab runs and ticks record the
-- newest row, so a later drift is explained.
CREATE TABLE lake_restores (
    restored_at TIMESTAMP NOT NULL PRIMARY KEY,
    backup_id   VARCHAR   NOT NULL,
    backup_at   TIMESTAMP
);

-- REQ-DATA-UNI-7: the permanent id of the instrument each ticker names
-- (store/instrument_ids.py). ticker is the key bars, membership and the
-- other tables use, so they join on it. When a company changes its ticker
-- the id moves to the new key, and the old key gets a new id for whoever
-- uses it next. held_since: the first day we know this key held this id.
-- isin: the first ISIN seen with the id, the proof used when a vendor
-- moves a company to an _old key.
CREATE TABLE instrument_ids (
    ticker        VARCHAR   NOT NULL PRIMARY KEY,
    instrument_id VARCHAR   NOT NULL,
    isin          VARCHAR,
    held_since    DATE      NOT NULL,
    assigned_at   TIMESTAMP NOT NULL
);

-- Every time a key took another id, append only. same_instrument is true
-- when old_id was a second id of the company new_id names, so old_id still
-- finds it.
CREATE TABLE instrument_id_changes (
    ticker          VARCHAR   NOT NULL,
    old_id          VARCHAR,
    new_id          VARCHAR   NOT NULL,
    reason          VARCHAR   NOT NULL,
    effective       DATE      NOT NULL,
    same_instrument BOOLEAN   NOT NULL,
    known_at        TIMESTAMP NOT NULL
);

INSERT INTO instrument_ids (ticker, instrument_id, isin, held_since, assigned_at)
SELECT id, 'ins_' || replace(CAST(uuid() AS VARCHAR), '-', ''), isin,
       CAST(now() AT TIME ZONE 'UTC' AS DATE), CAST(now() AT TIME ZONE 'UTC' AS TIMESTAMP)
  FROM instruments;
