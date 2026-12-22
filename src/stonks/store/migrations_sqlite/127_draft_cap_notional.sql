-- CHAT-SAFE-23: a draft's notional in the envelope's cap currency, converted
-- at the latest stored FX rate when the draft was made. The daily cap adds
-- these amounts. converted_notional stays the amount in the portfolio's base
-- currency that the card shows (CHAT-GENUI-24). NULL when no cap applied.
ALTER TABLE order_drafts ADD COLUMN cap_notional REAL;
