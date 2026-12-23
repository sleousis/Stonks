# Security policy

Please report a vulnerability privately through GitHub: **Security > Report a vulnerability** on this repository, or open the form directly at https://github.com/sleousis/Stonks/security/advisories/new. Do not open a public issue.

Include what you found, how to reproduce it, and the impact. You will get a reply within a few days.

Each running Stonks also answers `/.well-known/security.txt` (RFC 9116) with this form and, when its admin set one, the admin's own contact address.

## Disclosure

- We confirm the report within 7 days and tell you what we plan to do.
- We aim to release a fix within 90 days, sooner for a hole that reaches real-money orders or secrets.
- We publish a GitHub security advisory when the fix is out, and name you if you want.
- Please keep the details private until then.

Secrets (API keys, tokens) must never be committed. They are read only from environment variables; see `.env.example`.

How sign-in, second factor, API tokens and roles work: `docs/security.md`.

What is in place and what is not, against OWASP ASVS 5.0 level 2: `docs/security-asvs.md`.
