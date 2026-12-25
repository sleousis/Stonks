-- two-way: the old version ignores the column.
-- What made each model version (REQ-STRAT-MODEL-16, P46): the data
-- fingerprint hash, window and interval of the fit, and the code identity
-- (git sha, source hash, Stonks version, uv.lock hash), as JSON. Written once
-- with the row by ModelVersionRegistry (registry/lineage.py). The baseline
-- takes it from its lab run's manifest. NULL on rows from before this
-- migration and on a baseline registered without a manifest.
ALTER TABLE model_versions ADD COLUMN lineage_json TEXT;
