-- The last refresh of a universe that did not finish (REQ-UNIV-SET-25).
--
-- A refresh writes its row before it starts and deletes it in the same
-- transaction that replaces the members. So a row here means the members
-- are still the ones of the last good refresh, whether the refresh failed
-- (error says why, in plain words) or the process died in the middle.
-- Kept apart from universe_definitions, which is part of the fingerprint
-- that decides when lab workers copy the lake again.
CREATE TABLE universe_refresh_failures (
    universe_id VARCHAR   PRIMARY KEY,
    failed_at   TIMESTAMP NOT NULL,
    error       VARCHAR   NOT NULL
);
