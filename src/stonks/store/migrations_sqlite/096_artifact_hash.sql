-- The hash of a strategy's saved files (REQ-STRAT-REG-18).
--
-- artifact_sha256 is written with the row, when the bundle is stored, and
-- compared each time the bundle is loaded (registry/integrity.py). A
-- bundle that changed since is refused. Rows from before this migration
-- hold NULL and load unchecked until the daily strategy_reviews job
-- records the hash their files have then.

ALTER TABLE strategies ADD COLUMN artifact_sha256 TEXT;
ALTER TABLE model_versions ADD COLUMN artifact_sha256 TEXT;
