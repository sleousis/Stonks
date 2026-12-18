-- Calendar versions and estimated report dates (REQ-UNIV-CAL-4, CAL-5).
--
-- earnings_calendar and dividend_calendar stay the latest view. Each one
-- gets a <table>_versions twin that keeps every change with known_at, the
-- time Stonks first saw it (naive UTC), as the reference tables do (026).
-- A backtest reads the version known at its decision, so a report date
-- that moved later, or an estimate revised later, never leaks backward
-- (P12). A later migration that adds a column to one of these tables must
-- add it to its twin too.
--
-- earnings_calendar.date_status says whether the company confirmed the
-- report date: 'confirmed' or 'estimated', NULL when the source does not
-- say. Adapters map vendor flags into these values at parse time (the
-- row schema checks them: DuckDB adds no CHECK with ADD COLUMN).
ALTER TABLE earnings_calendar ADD COLUMN date_status VARCHAR;

CREATE TABLE earnings_calendar_versions (
    ticker              VARCHAR   NOT NULL,
    period_end          DATE      NOT NULL,
    report_date         DATE      NOT NULL,
    before_after_market VARCHAR,
    date_status         VARCHAR,
    currency            VARCHAR,
    eps_estimate        DOUBLE,
    eps_actual          DOUBLE,
    eps_difference      DOUBLE,
    surprise_percent    DOUBLE,
    source              VARCHAR   NOT NULL,
    known_at            TIMESTAMP NOT NULL,
    PRIMARY KEY (ticker, period_end, known_at)
);

CREATE TABLE dividend_calendar_versions (
    ticker           VARCHAR   NOT NULL,
    ex_date          DATE      NOT NULL,
    amount           DOUBLE,
    currency         VARCHAR,
    record_date      DATE,
    pay_date         DATE,
    declaration_date DATE,
    source           VARCHAR   NOT NULL,
    known_at         TIMESTAMP NOT NULL,
    PRIMARY KEY (ticker, ex_date, known_at)
);

-- The rows stored before this migration are their own first version, seen
-- when they were last written. Their earlier values are not known.
INSERT INTO earnings_calendar_versions
SELECT ticker, period_end, report_date, before_after_market, NULL, currency, eps_estimate,
       eps_actual, eps_difference, surprise_percent, source, updated_at
  FROM earnings_calendar;

INSERT INTO dividend_calendar_versions
SELECT ticker, ex_date, amount, currency, record_date, pay_date, declaration_date, source,
       updated_at
  FROM dividend_calendar;
