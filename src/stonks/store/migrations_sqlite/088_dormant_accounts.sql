-- Dormant accounts (REQ-QUAL-OPEN-23, Owner QUAL8 and ACCT11): an account
-- with no sign-in for 24 months gets a warning, and is erased 30 days
-- later unless the person signs in. retention/dormant.py is the only
-- writer; it stamps the warning here and audits it (`account.dormant_warned`).
ALTER TABLE users ADD COLUMN dormant_warned_at TEXT;
