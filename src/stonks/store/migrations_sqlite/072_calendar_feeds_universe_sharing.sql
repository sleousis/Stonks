-- Calendar feeds and the Google Calendar push (REQ-UNIV-CAL-17, -23, -24).
--
-- calendar_feeds: one row per iCalendar feed token. Only the SHA-256 of the
-- token is stored; the token itself is shown once. A token reads only its
-- owner's feed. Revoking sets revoked_at and the feed URL stops working at
-- once. `app/calendar_feeds.py` is the only writer.
CREATE TABLE IF NOT EXISTS calendar_feeds (
    id           TEXT PRIMARY KEY,                       -- cf_<hex>
    user_id      TEXT NOT NULL REFERENCES users(id),
    token_hash   TEXT NOT NULL UNIQUE,
    created_at   TEXT NOT NULL,
    revoked_at   TEXT,
    last_read_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_calendar_feeds_user ON calendar_feeds(user_id, revoked_at);

-- calendar_push_links: a person's link to a calendar provider (Google)
-- through OAuth consent. The refresh token is sealed with
-- STONKS_SECRET_KEYS. Disconnecting revokes the grant at the provider and
-- deletes the row. pushed_json lists the event keys pushed last time, so a
-- push can remove events that left the person's calendar.
CREATE TABLE IF NOT EXISTS calendar_push_links (
    user_id           TEXT PRIMARY KEY REFERENCES users(id),
    provider          TEXT NOT NULL,
    refresh_token_enc TEXT NOT NULL,
    calendar_id       TEXT,
    calendar_name     TEXT,
    connected_at      TEXT NOT NULL,
    last_push_at      TEXT,
    last_error        TEXT,
    pushed_json       TEXT NOT NULL DEFAULT '[]'
);

-- One-time OAuth state values: a consent started by this person, valid for
-- 15 minutes, deleted when used.
CREATE TABLE IF NOT EXISTS calendar_push_states (
    state      TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id),
    provider   TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Who owns a stored universe and whether it is shared with everyone
-- (REQ-UNIV-SET-23, Owner UNIV1: one switch, no named groups). The
-- definitions live in the lake; this row lives in state so a share change
-- never waits for the lake writer. A universe with no row predates
-- ownership and stays readable by everyone, as before.
-- `app/universe_access.py` is the only writer.
CREATE TABLE IF NOT EXISTS universe_access (
    universe_id TEXT PRIMARY KEY,
    owner_id    TEXT NOT NULL REFERENCES users(id),
    shared      INTEGER NOT NULL DEFAULT 0 CHECK (shared IN (0, 1)),
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_universe_access_owner ON universe_access(owner_id);
