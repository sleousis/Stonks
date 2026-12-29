-- two-way: the old version ignores the column and the tables, and a system it
-- saves with no origin_id counts as its own origin.
-- One trial count per ranking system and its copies (REQ-LEAD-RANK-8).
-- origin_id is the system a copy was first made from (its own id for a
-- system that is no copy). ranking_lineage remembers every tree a person
-- saved, so a system deleted and saved again, or saved twice under two
-- names, joins the count of the first one.
ALTER TABLE ranking_systems ADD COLUMN origin_id TEXT;
UPDATE ranking_systems SET origin_id = id;

CREATE TABLE IF NOT EXISTS ranking_lineage (
    owner_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL,                  -- the tree without its names
    origin_id   TEXT NOT NULL,
    PRIMARY KEY (owner_id, fingerprint)
);

-- Trained ranking models as factors (REQ-LEAD-RANK-18). A model is one
-- recipe (factors, universe, label) trained again at each cutoff. A date
-- in the past uses the newest version whose data ended a label length
-- before it. The model files are under <artifacts>/ranking_models/<id>/.
CREATE TABLE IF NOT EXISTS ranking_models (
    id          TEXT PRIMARY KEY,               -- rkm_<hex>
    owner_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    recipe_json TEXT NOT NULL,                  -- RankingModelRecipe
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (owner_id, name)
);

CREATE TABLE IF NOT EXISTS ranking_model_versions (
    model_id        TEXT NOT NULL REFERENCES ranking_models(id) ON DELETE CASCADE,
    data_end        TEXT NOT NULL,              -- last day any training row or label read
    train_start     TEXT NOT NULL,
    label_bars      INTEGER NOT NULL,           -- sessions a label spans
    status          TEXT NOT NULL CHECK (status IN ('ready', 'failed')),
    artifact_path   TEXT,                       -- relative to the artifacts folder
    artifact_sha256 TEXT,
    fit_json        TEXT NOT NULL DEFAULT '{}',
    error           TEXT,                       -- plain words
    created_at      TEXT NOT NULL,
    PRIMARY KEY (model_id, data_end)
);
