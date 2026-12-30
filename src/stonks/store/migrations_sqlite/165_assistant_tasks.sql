-- two-way: the old version has no reader of these tables.
-- Tasks of a person's own for the assistant (CHAT-TASK).
--
-- assistant_tasks        a saved question, its schedule and an optional
--                        condition. next_run_at is the claim: the run that
--                        moves it on is the only one that starts. last_evidence
--                        is the digest of the data the person was last told
--                        about, so the same data twice stays silent.
-- assistant_task_runs    how each run ended, for the task's history. One row
--                        per task and time. Its chat may be deleted before it.
-- assistant_task_pauses  a row pauses every task and briefing of the person.
CREATE TABLE IF NOT EXISTS assistant_tasks (
    id             TEXT PRIMARY KEY,               -- tsk_<hex>
    owner_id       TEXT NOT NULL REFERENCES users(id),
    title          TEXT NOT NULL,
    question       TEXT NOT NULL,
    condition      TEXT,
    schedule_json  TEXT NOT NULL,
    portfolio_id   TEXT,
    enabled        INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    next_run_at    TEXT,                           -- UTC, null while off
    last_evidence  TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_assistant_tasks_owner ON assistant_tasks(owner_id, created_at);
CREATE INDEX IF NOT EXISTS idx_assistant_tasks_due
    ON assistant_tasks(next_run_at) WHERE enabled = 1;

CREATE TABLE IF NOT EXISTS assistant_task_runs (
    id              TEXT PRIMARY KEY,              -- trr_<hex>
    task_id         TEXT NOT NULL REFERENCES assistant_tasks(id) ON DELETE CASCADE,
    owner_id        TEXT NOT NULL REFERENCES users(id),
    scheduled_for   TEXT NOT NULL,
    started_at      TEXT NOT NULL,
    finished_at     TEXT,
    status          TEXT NOT NULL
                    CHECK (status IN ('running', 'told', 'quiet', 'failed', 'missed', 'stopped')),
    reason          TEXT,
    manual          INTEGER NOT NULL DEFAULT 0 CHECK (manual IN (0, 1)),
    conversation_id TEXT,
    turn_id         TEXT,
    UNIQUE (task_id, scheduled_for)
);

CREATE INDEX IF NOT EXISTS idx_assistant_task_runs_open
    ON assistant_task_runs(status) WHERE status = 'running';

CREATE TABLE IF NOT EXISTS assistant_task_pauses (
    user_id    TEXT PRIMARY KEY REFERENCES users(id),
    paused_at  TEXT NOT NULL
);
