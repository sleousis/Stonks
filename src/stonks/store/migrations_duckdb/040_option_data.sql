-- Option data care (REQ-ADV-OPTDATA-10, -17).
--
-- option_iv_history: one at-the-money implied vol per underlying, quote day
-- and expiry bucket (days to expiry), worked out from that day's stored
-- chain after each option ingest. A row is known on its own quote day, so
-- IV rank and IV percentile read only rows dated on or before the decision
-- day (P12). source names the chain's sources, comma separated.
CREATE TABLE option_iv_history (
    underlying   VARCHAR   NOT NULL,
    as_of        DATE      NOT NULL,
    bucket_days  INTEGER   NOT NULL CHECK (bucket_days > 0),
    atm_iv       DOUBLE    NOT NULL CHECK (atm_iv > 0),
    source       VARCHAR   NOT NULL,
    computed_at  TIMESTAMP NOT NULL,
    PRIMARY KEY (underlying, as_of, bucket_days)
);

-- ingest_runs.rows_written: rows a run stored (option quotes for an options
-- run), so its row in job history says how much landed.
ALTER TABLE ingest_runs ADD COLUMN rows_written BIGINT;
