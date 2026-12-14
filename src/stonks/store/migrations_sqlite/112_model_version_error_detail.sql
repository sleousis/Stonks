-- two-way: the version before shows the plain sentence, and the raw text stays in error_detail.
--
-- The raw error of a failed refit, for admins only (REQ-STRAT-XC-2,
-- REQ-STRAT-SEC-8). model_versions.error holds one plain sentence for
-- everyone, like jobs.error and lab_runs.error.
--
-- Rows written before this migration kept the raw error in error, so it
-- moves. Their rows in the append-only event log keep the raw text as the
-- reason, and the service layer shows it to admins only.
ALTER TABLE model_versions ADD COLUMN error_detail TEXT;
UPDATE model_versions
   SET error_detail = error,
       error = 'The refit failed, so the live model stays. Ask an admin to look at the details.'
 WHERE error IS NOT NULL;
