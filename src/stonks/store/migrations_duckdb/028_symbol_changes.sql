-- Ticker changes that move a company's price history to another key
-- (universes/member_keys.py). An index history names a member by the
-- symbol it had then; the vendor keeps a renamed company's whole history
-- under its symbol of today. A row says: from valid_from (NULL: from the
-- start) until valid_to the company traded as old_symbol; its history now
-- sits under new_symbol.
--
-- The curated seed shipped with Stonks (universes/symbol_changes.py) is
-- read from code; this table holds rows from a vendor feed or added by an
-- operator. known_at is when Stonks first stored the row (P12).
CREATE TABLE symbol_changes (
    old_symbol  VARCHAR NOT NULL,
    new_symbol  VARCHAR NOT NULL,
    valid_from  DATE,
    valid_to    DATE NOT NULL,
    source      VARCHAR NOT NULL,
    note        VARCHAR,
    known_at    TIMESTAMP NOT NULL,
    PRIMARY KEY (old_symbol, valid_to, source)
);
