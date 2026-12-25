-- When an order was last sent to its broker. A rerun may send an order
-- again under the same client id after it was rejected or cancelled:
-- created_at keeps the first time, sent_at moves. The reconcile checks read
-- from it which session the order is for. NULL on older rows, which count
-- from created_at.
ALTER TABLE orders ADD COLUMN sent_at TEXT;
