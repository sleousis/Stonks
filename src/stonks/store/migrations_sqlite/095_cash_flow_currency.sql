-- A deposit or withdrawal made in another currency (REQ-BOOKS-CF-8).
--
-- amount stays what moved the book's cash, in its base currency, so every
-- reader keeps working. These three say what was paid in and the rate that
-- turned it into amount. All NULL when it was in the base currency.
ALTER TABLE portfolio_cash_flows ADD COLUMN original_amount REAL;
ALTER TABLE portfolio_cash_flows ADD COLUMN original_currency TEXT;
ALTER TABLE portfolio_cash_flows ADD COLUMN fx_rate REAL;  -- base units per original unit
