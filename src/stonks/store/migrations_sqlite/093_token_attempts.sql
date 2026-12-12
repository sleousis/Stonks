-- Failed bearer tokens count toward the same per-IP limit as failed
-- sign-ins (REQ-API-AUTH-19). They are stored in login_attempts with
-- stage 'token' and no email.
--
-- SQLite cannot change a CHECK, so login_attempts is rebuilt: rows, ids,
-- indexes and the AUTOINCREMENT counter stay.

CREATE TEMP TABLE _attempts_093 AS SELECT * FROM login_attempts;
CREATE TEMP TABLE _seq_093 AS SELECT name, seq FROM sqlite_sequence WHERE name = 'login_attempts';

DROP INDEX IF EXISTS idx_login_attempts_email;
DROP INDEX IF EXISTS idx_login_attempts_ip;
DROP TABLE login_attempts;

CREATE TABLE login_attempts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    email      TEXT,
    ip         TEXT,
    stage      TEXT NOT NULL CHECK (stage IN ('password', 'mfa', 'token')),
    success    INTEGER NOT NULL CHECK (success IN (0, 1)),
    created_at TEXT NOT NULL
);

INSERT INTO login_attempts (id, email, ip, stage, success, created_at)
    SELECT id, email, ip, stage, success, created_at FROM _attempts_093;

DELETE FROM sqlite_sequence WHERE name = 'login_attempts';
INSERT INTO sqlite_sequence (name, seq) SELECT name, seq FROM _seq_093;

CREATE INDEX IF NOT EXISTS idx_login_attempts_email ON login_attempts(email, created_at);
CREATE INDEX IF NOT EXISTS idx_login_attempts_ip ON login_attempts(ip, created_at);

DROP TABLE _attempts_093;
DROP TABLE _seq_093;
