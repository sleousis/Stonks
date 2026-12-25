-- Dated futures contracts (REQ-LEAD-FUT-1). Research and paper only.
--
-- Every field that turns a quote into money or says when a holder must be
-- out is a column. NULL means not known, and a contract with any of
-- multiplier, tick_size, currency, session, first_notice, last_trade or
-- settlement NULL gets no price (src/stonks/core/futures.py). Prices live
-- in bars under the contract's symbol like any other instrument.
CREATE TABLE futures_contracts (
    symbol         VARCHAR   PRIMARY KEY,
    root           VARCHAR   NOT NULL,
    asset_class    VARCHAR   NOT NULL DEFAULT 'equity',
    exchange       VARCHAR,
    multiplier     DOUBLE,
    tick_size      DOUBLE,
    currency       VARCHAR,
    session        VARCHAR,
    first_notice   DATE,
    last_trade     DATE,
    settlement     VARCHAR,
    initial_margin DOUBLE,
    updated_at     TIMESTAMP NOT NULL
);
