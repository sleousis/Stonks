-- Tax files keep what they were made with (REQ-BOOKS-AUD-3,
-- REQ-BOOKS-INT-4, REQ-BOOKS-FX-8).
--
-- tax_year_data: which exchange rates and corporate actions a closed
-- year's files use: those Stonks knew at known_at. The first file made
-- after the year closed adds the first row. A rebuild adds the next one.
-- The newest row of a portfolio and year counts.
--
-- tax_files: every tax CSV as it was made, with the settings it used, when
-- and by whom. A file equal to the newest one of its kind and period adds
-- no row. The yearly pack is made of these files.
--
-- Both are append only: the triggers refuse every update and delete.

CREATE TABLE tax_year_data (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id  TEXT NOT NULL,
    year          INTEGER NOT NULL,
    known_at      TEXT NOT NULL,          -- ISO-8601 UTC
    set_by        TEXT NOT NULL           -- "user:<id>" | "service:<name>"
);

CREATE INDEX idx_tax_year_data_year ON tax_year_data(portfolio_id, year, id);

CREATE TABLE tax_files (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id   TEXT NOT NULL,
    kind           TEXT NOT NULL CHECK (kind IN ('gains', 'dividends', 'open_lots',
                                                 'fees', 'interest')),
    year           INTEGER NOT NULL,
    name           TEXT NOT NULL,         -- gains-2025.csv, open-lots-2025-12-31.csv
    made_at        TEXT NOT NULL,         -- ISO-8601 UTC
    made_by        TEXT NOT NULL,
    data_known_at  TEXT NOT NULL,         -- the rates and corporate actions used
    settings_json  TEXT NOT NULL,         -- base currency and tax settings used
    sha256         TEXT NOT NULL,         -- of content, UTF-8
    content        TEXT NOT NULL
);

CREATE INDEX idx_tax_files_name ON tax_files(portfolio_id, name, id);
CREATE INDEX idx_tax_files_year ON tax_files(portfolio_id, year, id);

CREATE TRIGGER tax_year_data_no_update BEFORE UPDATE ON tax_year_data
BEGIN SELECT RAISE(ABORT, 'tax_year_data is append-only'); END;
CREATE TRIGGER tax_year_data_no_delete BEFORE DELETE ON tax_year_data
BEGIN SELECT RAISE(ABORT, 'tax_year_data is append-only'); END;
CREATE TRIGGER tax_files_no_update BEFORE UPDATE ON tax_files
BEGIN SELECT RAISE(ABORT, 'tax_files is append-only'); END;
CREATE TRIGGER tax_files_no_delete BEFORE DELETE ON tax_files
BEGIN SELECT RAISE(ABORT, 'tax_files is append-only'); END;
