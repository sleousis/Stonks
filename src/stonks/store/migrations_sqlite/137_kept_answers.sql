-- An answer that shows a secret once (a new API token, recovery codes, a
-- private link) is no longer kept for a repeated Idempotency-Key, and a
-- request's fingerprint is salted (REQ-API-WRITE-2, app/idempotency.py).
--
-- one-way: the kept answers and plain fingerprints of the last 24 hours are
--          cleared.

-- The cleared content is overwritten, not only freed.
PRAGMA secure_delete = ON;

-- Nothing says which route an older answer came from, so every kept success
-- goes. Its status stays, so a repeat still does not run again.
UPDATE idempotency_keys
   SET body = X'', content_type = 'shown-once'
 WHERE status BETWEEN 200 AND 299;

-- An empty fingerprint: the key alone names the request until the row
-- expires.
UPDATE idempotency_keys SET fingerprint = '';
