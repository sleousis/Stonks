-- two-way: the old version ignores the column.
-- Which version of a Studio draft this is (REQ-FLOW-VER-2). Every save that
-- changes the draft adds one. A save that names the revision it started from
-- is refused when the draft moved on since, so two open pages never overwrite
-- each other. Written only by `StudioService.update_draft`.
ALTER TABLE strategy_drafts ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
