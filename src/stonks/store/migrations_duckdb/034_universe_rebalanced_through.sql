-- The last rebalance date an open-ended rule universe has evaluated
-- (REQ-UNIV-SET-6). The next refresh keeps the members stored up to this
-- date and evaluates only the rebalance dates after it, so a refresh never
-- rewrites the past. A changed definition sets it back to NULL, which
-- evaluates the rule again from its start. NULL for every other kind.
ALTER TABLE universe_definitions ADD COLUMN rebalanced_through DATE;
