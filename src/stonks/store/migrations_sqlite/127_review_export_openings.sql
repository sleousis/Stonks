-- Reviews on trades a holdings export opened (REQ-BOOKS-JRN-28).
--
-- A trade's id is its opening fill's id, 1000000000000 plus the id of the
-- broker_activities row that opened it, or from 2000000000000 on for shares
-- only a holdings export explains (stonks.connections.outside_trades). That
-- last id is made from the portfolio, the day and the symbol, so no row
-- holds it: the check asks that the portfolio has a holdings export. The
-- journal only takes a review of a trade it shows.
--
-- two-way: only the insert check of trade_annotations changes. The previous
-- release keeps such a review and lists it as an orphaned one.

DROP TRIGGER IF EXISTS trade_annotations_portfolio_check;

CREATE TRIGGER trade_annotations_portfolio_check
BEFORE INSERT ON trade_annotations
WHEN NEW.portfolio_id IS NOT (
    CASE
    WHEN NEW.trade_id < 1000000000000 THEN (
        SELECT COALESCE(f.portfolio_id, o.portfolio_id)
          FROM fills f LEFT JOIN orders o ON o.client_id = f.order_client_id
         WHERE f.id = NEW.trade_id)
    WHEN NEW.trade_id < 2000000000000 THEN (
        SELECT a.portfolio_id FROM broker_activities a
         WHERE a.id = NEW.trade_id - 1000000000000)
    ELSE (
        SELECT i.portfolio_id FROM statement_imports i
         WHERE i.portfolio_id = NEW.portfolio_id AND i.kind = 'holdings' LIMIT 1)
    END
)
BEGIN
    SELECT RAISE(ABORT, 'trade_annotations.portfolio_id must be its trade''s portfolio');
END;
