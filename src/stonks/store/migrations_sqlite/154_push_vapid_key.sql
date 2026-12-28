-- The VAPID public key each push subscription was made with
-- (REQ-NOTIF-PUSH-13). After the server's key pair changes, a device still on
-- the old key is skipped (the push service would refuse it), moves to the new
-- key on its next visit without a prompt, and health counts the ones left.
-- NULL: made before this column existed, so the key is not known.

ALTER TABLE push_subscriptions ADD COLUMN vapid_key TEXT;
