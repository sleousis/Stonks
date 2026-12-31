-- Reads of tables that grow for the life of an install, each with its index.

-- The daily clean-up of old notifications deletes feed rows that no
-- notification points to, and looked through every notification for each.
CREATE INDEX IF NOT EXISTS idx_outbox_alert ON notification_outbox(alert_id);

-- The same for a purged chat: these rows name it and had no index for it.
CREATE INDEX IF NOT EXISTS idx_pending_actions_conversation
    ON assistant_pending_actions(conversation_id);
CREATE INDEX IF NOT EXISTS idx_queue_conversation ON assistant_queue(conversation_id);
CREATE INDEX IF NOT EXISTS idx_tool_results_conversation
    ON assistant_tool_results(conversation_id);

-- A trading run's row carries its whole summary, up to hundreds of
-- kilobytes. The newest runs were found by sorting all of them.
CREATE INDEX IF NOT EXISTS idx_tick_runs_started ON tick_runs(started_at);
CREATE INDEX IF NOT EXISTS idx_tick_runs_finished ON tick_runs(finished_at);

-- The audit log is never pruned and is searched by what was done and by
-- what it was done to. The id comes last, so the newest row needs no sort.
CREATE INDEX IF NOT EXISTS idx_audit_log_action ON audit_log(action, id);
CREATE INDEX IF NOT EXISTS idx_audit_log_target ON audit_log(target_kind, target_id, id);
