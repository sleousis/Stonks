-- two-way: the old version ignores the column.
-- When a person's time zone was set (REQ-ACCT-ID-9): from the browser at
-- sign-up or first sign-in, or by the person in the profile. NULL means
-- nobody set one, so `users.timezone` still holds its 'UTC' default and the
-- console fills it in. Written only by `UserRepository.set_timezone` and
-- the sign-up.
ALTER TABLE users ADD COLUMN timezone_set_at TEXT;

-- A zone that is not the default was put there on purpose.
UPDATE users SET timezone_set_at = created_at WHERE timezone <> 'UTC';
