-- Owner decisions BOOKS1, BOOKS2 and BOOKS7 (2026-12-06).
--
-- portfolio_tax_settings   gains jurisdiction 'cy' (Cyprus, REQ-BOOKS-TAX-16)
--                          and domicile: whether the owner is domiciled in
--                          Cyprus for the Special Defence Contribution on
--                          dividends (REQ-BOOKS-TAX-26). The owner's own
--                          books are non-domiciled, the default. SQLite
--                          cannot change a CHECK, so the table is rebuilt.
-- journal_day_notes        one note per portfolio and trading day: the plan
--                          before the session and the review after it
--                          (REQ-BOOKS-JRN-17).
-- journal_review_images    up to 3 chart screenshots per trade review, each
--                          at most 5 MB, private to the portfolio's owner
--                          (REQ-BOOKS-JRN-19).
--
-- two-way: the rebuilt table keeps every row.

CREATE TABLE portfolio_tax_settings_new (
    portfolio_id TEXT PRIMARY KEY REFERENCES portfolios(id) ON DELETE CASCADE,
    jurisdiction TEXT NOT NULL DEFAULT 'us' CHECK (jurisdiction IN ('us', 'eu', 'uk', 'cy')),
    lot_method   TEXT NOT NULL DEFAULT 'fifo' CHECK (lot_method IN ('fifo', 'specific')),
    wash_sales   INTEGER NOT NULL DEFAULT 1 CHECK (wash_sales IN (0, 1)),
    domicile     TEXT NOT NULL DEFAULT 'non_domiciled'
                 CHECK (domicile IN ('domiciled', 'non_domiciled')),
    updated_at   TEXT NOT NULL,
    updated_by   TEXT NOT NULL
);

INSERT INTO portfolio_tax_settings_new (portfolio_id, jurisdiction, lot_method, wash_sales,
                                        updated_at, updated_by)
SELECT portfolio_id, jurisdiction, lot_method, wash_sales, updated_at, updated_by
  FROM portfolio_tax_settings;

DROP TABLE portfolio_tax_settings;
ALTER TABLE portfolio_tax_settings_new RENAME TO portfolio_tax_settings;

CREATE TABLE IF NOT EXISTS journal_day_notes (
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    day          TEXT NOT NULL CHECK (length(day) = 10),      -- YYYY-MM-DD
    plan         TEXT CHECK (plan IS NULL OR length(plan) <= 4000),
    review       TEXT CHECK (review IS NULL OR length(review) <= 4000),
    updated_by   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    PRIMARY KEY (portfolio_id, day)
);

CREATE TABLE IF NOT EXISTS journal_review_images (
    id            TEXT PRIMARY KEY,                           -- img_<hex>
    portfolio_id  TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    trade_id      INTEGER NOT NULL,                           -- the opening fill
    content_type  TEXT NOT NULL CHECK (content_type IN ('image/png', 'image/jpeg', 'image/webp')),
    size_bytes    INTEGER NOT NULL CHECK (size_bytes BETWEEN 1 AND 5242880),
    data          BLOB NOT NULL,
    created_by    TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_journal_review_images_trade
    ON journal_review_images(portfolio_id, trade_id);

CREATE TRIGGER IF NOT EXISTS journal_review_images_at_most_three
BEFORE INSERT ON journal_review_images
WHEN (SELECT COUNT(*) FROM journal_review_images
       WHERE portfolio_id = NEW.portfolio_id AND trade_id = NEW.trade_id) >= 3
BEGIN
    SELECT RAISE(ABORT, 'a trade review holds at most 3 images');
END;
