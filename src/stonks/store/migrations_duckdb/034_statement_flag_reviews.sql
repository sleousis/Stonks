-- two-way: a new table the old version never reads.
--
-- Statement flags an admin looked at (REQ-DATA-QUAL-17). The audit replaces
-- statement_flags on every run, so the review lives here under the same
-- key. It holds only while the flag says the same thing: `detail` carries
-- the figures, so a flag with new figures comes back as not reviewed. Who
-- reviewed what and why is also in the state database's audit_log.
CREATE TABLE statement_flag_reviews (
    ticker      VARCHAR   NOT NULL,
    period_end  DATE      NOT NULL,
    frequency   VARCHAR   NOT NULL,
    check_id    VARCHAR   NOT NULL,
    detail      VARCHAR   NOT NULL,
    reason      VARCHAR   NOT NULL,
    reviewed_by VARCHAR   NOT NULL,
    reviewed_at TIMESTAMP NOT NULL,
    PRIMARY KEY (ticker, period_end, frequency, check_id)
);
