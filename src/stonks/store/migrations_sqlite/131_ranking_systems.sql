-- Saved ranking systems (REQ-LEAD-RANK-1): a person's own tree of factors
-- or formulas with weights, groups and directions. spec_json is a
-- RankingSpec (stonks.factors.ranking). Never shared, like saved screens.
CREATE TABLE IF NOT EXISTS ranking_systems (
    id         TEXT PRIMARY KEY,                -- rks_<hex>
    owner_id   TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    spec_json  TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (owner_id, name)
);

CREATE INDEX IF NOT EXISTS idx_ranking_systems_owner ON ranking_systems(owner_id, created_at);
