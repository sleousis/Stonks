"""Open sign-up (docs/design/open-signup.md): self-service accounts, email
confirmation, password reset, abuse limits and the seams they use
(``PasswordScreen``, ``EmailDomainPolicy``, ``CaptchaVerifier``,
``TransactionalMailer``). Import the modules directly; this package keeps
its ``__init__`` empty so ``stonks.config`` can import the settings."""
