-- The journal reads trades from outside Stonks (REQ-BOOKS-JRN-14, JRN-23,
-- JRN-24).
--
-- A trade's id is its opening fill's id, or 1000000000000 plus the id of the
-- broker_activities row (a broker sync or a CSV import) that opened it. The
-- two ranges never meet, and both tables use AUTOINCREMENT, so an id never
-- names another trade.
--
-- trade_annotations drops its foreign key to fills, so a trade opened by an
-- outside activity can carry a review, and a review outlives the fill or
-- activity that opened it (an import undo). Such a review is orphaned: it
-- stays, is listed on the Journal page with the ticker and dates kept here
-- (ticker, entry_at, exit_at, set at each save), and never shows on another
-- trade. Rows from before this migration get the ticker and entry time of
-- their fill.
--
-- The table is rebuilt (SQLite cannot drop a foreign key). trade_labels
-- points at it, so its rows are kept aside and put back.
--
-- two-way: the rebuilt tables keep every row.

CREATE TEMP TABLE _annotations_090 AS SELECT * FROM trade_annotations;
CREATE TEMP TABLE _labels_090 AS SELECT * FROM trade_labels;

DROP TRIGGER IF EXISTS trade_annotations_portfolio_check;
DROP INDEX IF EXISTS idx_trade_labels_label;
DROP TABLE trade_labels;
DROP TABLE trade_annotations;

CREATE TABLE trade_annotations (
    portfolio_id  TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    trade_id      INTEGER NOT NULL,   -- the opening fill, or 1e12 + broker_activities.id
    playbook_id   TEXT REFERENCES journal_playbooks(id) ON DELETE SET NULL,
    followed_plan INTEGER CHECK (followed_plan IS NULL OR followed_plan IN (0, 1)),
    review        TEXT,
    updated_by    TEXT NOT NULL,      -- "user:<id>" | "service:<name>"
    updated_at    TEXT NOT NULL,
    ticker        TEXT,               -- the trade as last reviewed, for an orphan
    entry_at      TEXT,
    exit_at       TEXT,               -- NULL while open
    PRIMARY KEY (portfolio_id, trade_id)
);

CREATE TABLE trade_labels (
    portfolio_id TEXT NOT NULL,
    trade_id     INTEGER NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('tag', 'mistake')),
    label        TEXT NOT NULL CHECK (length(trim(label)) BETWEEN 1 AND 40),
    PRIMARY KEY (portfolio_id, trade_id, kind, label),
    FOREIGN KEY (portfolio_id, trade_id)
        REFERENCES trade_annotations(portfolio_id, trade_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_trade_labels_label ON trade_labels(portfolio_id, kind, label);

INSERT INTO trade_annotations (portfolio_id, trade_id, playbook_id, followed_plan, review,
                               updated_by, updated_at, ticker, entry_at, exit_at)
SELECT a.portfolio_id, a.trade_id, a.playbook_id, a.followed_plan, a.review,
       a.updated_by, a.updated_at, f.ticker, f.filled_at, NULL
  FROM _annotations_090 a LEFT JOIN fills f ON f.id = a.trade_id;

INSERT INTO trade_labels SELECT * FROM _labels_090;

DROP TABLE _annotations_090;
DROP TABLE _labels_090;

-- A new review stays with its trade's portfolio: the fill's, or the
-- activity's for an outside trade.
CREATE TRIGGER IF NOT EXISTS trade_annotations_portfolio_check
BEFORE INSERT ON trade_annotations
WHEN NEW.portfolio_id IS NOT (
    CASE WHEN NEW.trade_id < 1000000000000 THEN (
        SELECT COALESCE(f.portfolio_id, o.portfolio_id)
          FROM fills f LEFT JOIN orders o ON o.client_id = f.order_client_id
         WHERE f.id = NEW.trade_id)
    ELSE (
        SELECT a.portfolio_id FROM broker_activities a
         WHERE a.id = NEW.trade_id - 1000000000000)
    END
)
BEGIN
    SELECT RAISE(ABORT, 'trade_annotations.portfolio_id must be its trade''s portfolio');
END;
