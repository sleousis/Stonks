-- Failed bearer tokens are limited per client IP like failed sign-ins
-- (REQ-API-AUTH-19). They are stored in login_attempts with stage
-- 'token' and no email.
--
-- SQLite cannot change a CHECK, so login_attempts is rebuilt: rows, ids,
-- columns, indexes and the AUTOINCREMENT counter stay.
--
-- two-way: the rebuilt table keeps every row, id and counter.

CREATE TEMP TABLE _attempts_110 AS SELECT * FROM login_attempts;
CREATE TEMP TABLE _seq_110 AS SELECT name, seq FROM sqlite_sequence WHERE name = 'login_attempts';

DROP INDEX IF EXISTS idx_login_attempts_email;
DROP INDEX IF EXISTS idx_login_attempts_ip;
DROP TABLE login_attempts;

CREATE TABLE login_attempts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    email      TEXT,
    ip         TEXT,
    stage      TEXT NOT NULL CHECK (stage IN ('password', 'mfa', 'token')),
    success    INTEGER NOT NULL CHECK (success IN (0, 1)),
    created_at TEXT NOT NULL,
    cleared_at TEXT,
    address_cleared_at TEXT
);

INSERT INTO login_attempts (id, email, ip, stage, success, created_at, cleared_at, address_cleared_at)
    SELECT id, email, ip, stage, success, created_at, cleared_at, address_cleared_at FROM _attempts_110;

DELETE FROM sqlite_sequence WHERE name = 'login_attempts';
INSERT INTO sqlite_sequence (name, seq) SELECT name, seq FROM _seq_110;

CREATE INDEX IF NOT EXISTS idx_login_attempts_email ON login_attempts(email, created_at);
CREATE INDEX IF NOT EXISTS idx_login_attempts_ip ON login_attempts(ip, created_at);

DROP TABLE _attempts_110;
DROP TABLE _seq_110;
