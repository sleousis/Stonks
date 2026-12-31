-- Calendar events a source stopped listing (REQ-NOTIF-EVENT-5).
--
-- A whole-market calendar refresh that no longer lists a future event it
-- once gave notes it here: the event was cancelled, or its date moved past
-- the days the refresh covers. No alert, calendar page or screen names it
-- from then on. When the source lists it again, relisted_at closes the row.
-- withdrawn_at and relisted_at are when Stonks saw it (naive UTC), so a read
-- on a past date knows what was listed then (P12).
CREATE TABLE calendar_withdrawals (
    calendar     VARCHAR   NOT NULL,   -- 'earnings' or 'dividends'
    ticker       VARCHAR   NOT NULL,
    event_key    DATE      NOT NULL,   -- earnings: period_end, dividends: ex_date
    withdrawn_at TIMESTAMP NOT NULL,
    relisted_at  TIMESTAMP,
    PRIMARY KEY (calendar, ticker, event_key, withdrawn_at)
);
