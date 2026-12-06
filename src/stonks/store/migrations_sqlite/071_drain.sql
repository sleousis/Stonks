-- The graceful drain every restart uses (docs/design/auto-deploy.md section
-- 12, REQ-OPS-CD-42 to CD-62). Nothing that runs is lost on a restart:
--
-- * jobs.held_at: asked for while the app drained; the row stays 'queued'
--   and starts after the restart (or when the drain is lifted).
-- * jobs.parked_at and jobs.resume_json: a job that stopped at a safe point
--   for the restart. The row goes back to 'queued' with the cursor the job
--   left (the tickers still to fetch, for example) and resumes from it.
-- * app_drain: one row per drain, so a crash while draining shows at the
--   next start, and the next start knows what the last drain paused.
--
-- The jobs status CHECK is unchanged: held and parked jobs are queued jobs
-- with a mark, so no table rebuild is needed.

ALTER TABLE jobs ADD COLUMN held_at TEXT;
ALTER TABLE jobs ADD COLUMN parked_at TEXT;
ALTER TABLE jobs ADD COLUMN resume_json TEXT;

CREATE TABLE IF NOT EXISTS app_drain (
    id             TEXT PRIMARY KEY,
    requested_by   TEXT NOT NULL,
    reason         TEXT NOT NULL,
    origin         TEXT NOT NULL,
    deploy_id      TEXT,
    started_at     TEXT NOT NULL,
    deadline_at    TEXT NOT NULL,
    expires_at     TEXT NOT NULL,
    state          TEXT NOT NULL CHECK (state IN
                     ('draining', 'drained', 'cancelled', 'expired', 'exiting', 'exited',
                      'refused')),
    long_jobs      TEXT NOT NULL DEFAULT 'wait' CHECK (long_jobs IN ('wait', 'checkpoint')),
    force          INTEGER NOT NULL DEFAULT 0,
    -- What the drain held, parked and waited for (a list of DrainItem).
    manifest_json  TEXT NOT NULL DEFAULT '[]',
    -- After the next start: what resumed (a ResumeReport).
    resume_json    TEXT,
    ended_at       TEXT
);

CREATE INDEX IF NOT EXISTS ix_app_drain_started ON app_drain (started_at);
