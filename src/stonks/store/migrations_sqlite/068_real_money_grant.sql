-- Real money needs an admin grant per person (REQ-ACCT-REG-20, Owner S2).
-- `accounts/real_money.py` is the only writer; every change is audited
-- (`user.real_money_granted`, `user.real_money_revoked`) with its reason.
-- Admins hold the grant by their role and need no row here.
--
-- two-way: only fills the two new columns.
ALTER TABLE users ADD COLUMN real_money_granted_at TEXT;
ALTER TABLE users ADD COLUMN real_money_granted_by TEXT;

-- People an admin created before the grant existed keep what they had: an
-- upgrade changes nothing for anyone already trading. Self-registered
-- accounts start without it.
UPDATE users
   SET real_money_granted_at = created_at,
       real_money_granted_by = 'migration'
 WHERE kind = 'human' AND origin = 'admin' AND real_money_granted_at IS NULL;
