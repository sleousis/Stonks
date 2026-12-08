-- The console language a person picked (REQ-QUAL-I18N-9): 'en' or 'el'.
-- NULL means no choice yet, so the console follows the browser. Written
-- only by `UserRepository.set_language`; the console applies it after
-- sign-in, so the choice follows the person to every browser.
ALTER TABLE users ADD COLUMN language TEXT CHECK (language IN ('en', 'el'));
