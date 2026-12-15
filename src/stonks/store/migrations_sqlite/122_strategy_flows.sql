-- A rule draft as blocks and connections (REQ-FLOW-DOC-1, REQ-FLOW-MIG-1).
--
-- flow_json is the strategy document (format "stonks.flow"). It stays NULL
-- until the owner first changes the strategy as blocks, and the version 1
-- rules in spec_json are the draft until then. From then on spec_json holds
-- the rules the blocks run as, or '{}' while the blocks are not finished.
--
-- view_json is the layout: where each block sits, its colour and whether it
-- is collapsed. It is apart from the document on purpose, because moving a
-- block never changes the strategy (REQ-FLOW-DOC-4).

ALTER TABLE strategy_drafts ADD COLUMN flow_json TEXT;
ALTER TABLE strategy_drafts ADD COLUMN view_json TEXT;
