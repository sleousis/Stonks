-- The deputy role (REQ-OPS-ABS-1, REQ-OPS-ABS-2, Owner OPS12): a person who
-- can only stop trading. two-way: the version before reads a viewer.
--
-- users.role carries a CHECK over viewer, trader and admin. Changing it means
-- rebuilding the table every other one refers to, so the deputy is kept as a
-- flag on a viewer row. Every query that reads users.role alone then sees the
-- role with the fewest rights. stonks.accounts.models (stored_role,
-- role_of_row) is the only place that turns the two columns into a role.
ALTER TABLE users ADD COLUMN is_deputy INTEGER NOT NULL DEFAULT 0
    CHECK (is_deputy = 0 OR (is_deputy = 1 AND role = 'viewer'));
