-- The region format a person picked for numbers, money and dates
-- (REQ-QUAL-I18N-4): a BCP 47 locale tag such as 'de-DE'. NULL means no
-- choice yet, so the console follows the browser. Written only by
-- `UserRepository.set_number_locale`; the console applies it after sign-in,
-- so the choice follows the person to every browser.
ALTER TABLE users ADD COLUMN number_locale TEXT
    CHECK (number_locale IS NULL OR length(number_locale) BETWEEN 2 AND 35);
