# Stonks strategies, Studio, registry and model lifecycle: requirements

Date: 2026-12-06. Branch baseline: feat/roadmap (b1e2d520). Area code: STRAT. Read only pass: no tests or servers were run, so every "existing" row cites code or a test that was read, not a test run. Completeness critic pass (same date): verified the key gap claims in code, fixed statuses, and added sections 12 to 16 (states, limits and performance, security and privacy, audit, interactions with other areas).

## How to read this

- Owner correction (2026-12-06): Stonks has open sign-up. Anyone who reaches the platform can register an account, and an admin can still create accounts. Rows here follow that. Rows marked "Intent review" come from the open sign-up and cross-area review of the same day. Sign-up itself is specified in [acct.md](acct.md) section 15 (REG).
- ID: `REQ-STRAT-<SUB>-<n>`. Numbers are stable. Add new items at the end of a section.
- Priority: must (v1 ships without it only by an owner decision), should (v1 target), could (later or if cheap).
- Status: existing (the code does it today, with file:line or test), partial (says what is missing), new (not built).
- Every requirement is one testable sentence.
- An "existing" row backed only by a doc sentence (no code or test read) is marked partial with "doc only".
- Words: the code says `shadow` and `active`, the console says On trial and Approved. Both mean the same here.
- Sources: code paths, docs, principles (P-numbers in `docs/principles.md`), and external URLs for researched practice.
  - SR 11-7: https://www.federalreserve.gov/supervisionreg/srletters/sr1107.htm (superseded on 2026-04-17 by SR 26-2: https://www.federalreserve.gov/supervisionreg/srletters/sr2602.htm, OCC Bulletin 2026-13: https://occ.treas.gov/news-issuances/bulletins/2026/bulletin-2026-13.html). Used as practice, not as a legal duty: Stonks is not a bank or an investment firm.
  - FINRA 15-09 (algorithm change management and testing): https://www.finra.org/rules-guidance/notices/15-09
  - EU RTS 6, Delegated Regulation 2017/589, Art. 5 to 7 (testing and deployment of algorithms): https://eur-lex.europa.eu/eli/reg_del/2017/589/oj
  - FDIC model risk examination module (inventory fields): https://www.fdic.gov/risk-management-manual-examination-policies/rc-mrm.pdf
  - MLflow model registry (versions, aliases, lineage): https://mlflow.org/docs/latest/ml/model-registry/
  - Composer no-code editor and backtests: https://help.composer.trade/article/216-creating-and-editing-algorithmic-trading-strategies-with-composer and https://help.composer.trade/article/215-7-how-do-backtests-work-in-composer

Bar for every item: never crash, never stall (a stated bar, not a P-number: `docs/principles.md` ends at P48), no look-ahead (P12), a reason on record for every human change (P41), real money never ambiguous, phone first, roles viewer, trader, admin enforced on the server.

## 1. Strategy contract and catalog (CAT)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-CAT-1 | Every catalogued strategy validates its params against its `parameter_spec` and fills defaults when built. | must | existing | `src/stonks/strategies/base.py:197`, `tests/unit/test_base_strategy.py` |
| REQ-STRAT-CAT-2 | Every strategy exposes a hypothesis card (hypothesis, alpha family, premise, label horizon, required history, asset classes) with safe defaults when a class declares none. | must | existing | `base.py:70-100` (`strategy_metadata`), `tests/unit/test_strategy_metadata.py`, P1 |
| REQ-STRAT-CAT-3 | A class whose metadata holds an unknown alpha family or premise fails at class definition. | should | existing | `base.py:116` (`_check_metadata`), `base.py:180` |
| REQ-STRAT-CAT-4 | The catalog lists every public class in `strategies/examples/` plus the six wrappers, keyed by id, without a hand-kept list. | must | existing | `src/stonks/lab/catalog.py:51-70`, `tests/unit/test_lab_catalog.py`, P44 |
| REQ-STRAT-CAT-5 | Outside packages add strategies through the `stonks.strategies` entry point group, and a plugin never replaces a built-in id. | should | existing | `lab/catalog.py:63-90`, `tests/unit/test_lab_plugins.py` |
| REQ-STRAT-CAT-6 | A class path sent by a client resolves only to a catalogued class, never to an arbitrary `module:Class`. | must | existing | `lab/catalog.py:93-103`, `app/strategies.py:288-309` |
| REQ-STRAT-CAT-7 | A wrapper's `inner_class_path` param resolves only to a catalogued class or a registered user strategy, never imports an arbitrary module. | must | existing | Proved exploitable first (2026-12-06): a module on `sys.path` named in `inner_class_path` ran its top-level code. Now `strategies/_wrapping.py` (`resolve_inner_strategy_class`) accepts only catalog paths, the rule strategy and `stonks_user_strategies.<stem>` (loaded sandboxed); `tests/unit/test_inner_class_path_guard.py`; Owner STRAT9 (2026-12-06) |
| REQ-STRAT-CAT-8 | A class without `estimate_return` and `decide` is refused for runs with a message naming what is missing. | must | existing | `lab/catalog.py:106-116` |
| REQ-STRAT-CAT-9 | A strategy declares `applicable_asset_classes`, and an `asset_classes` param overrides it as an explicit opt-in. | must | existing | `base.py:16-21`, `tests/integration/app/test_strategy_governance.py:143`, P37 |
| REQ-STRAT-CAT-10 | A short-capable strategy accepts `short_mode` (`flat` default, `short`) without declaring it, and a long-only instance's params stay unchanged. | must | existing | `base.py:23-29`, `base.py:230`, `tests/unit/test_strategy_short_mode.py` |
| REQ-STRAT-CAT-11 | A strategy names the reference tickers it reads but does not trade, and the lab copies their data into every snapshot. | must | existing | `base.py:103-114` (`strategy_data_tickers`) |
| REQ-STRAT-CAT-12 | A strategy reads only bars visible at its decision time, so a daily answer mid-session equals the previous close's answer. | must | existing | `tests/unit/test_strategy_lookahead.py:92-137`, P12 |
| REQ-STRAT-CAT-13 | Pinned outputs of every example strategy on fixed data fail the build when they change without a deliberate update. | should | existing | `tests/unit/test_strategy_outputs_pinned.py` |
| REQ-STRAT-CAT-14 | The strategy reference page lists every catalog id with a plain sentence, and a test fails when an id is missing from it. | should | partial | `docs/strategies/README.md` (47 ids); `tests/unit/test_catalog_plain_text.py` covers plain text, no test seen that ties the doc table to the catalog. P44 |
| REQ-STRAT-CAT-15 | A registered strategy whose class can no longer load still lists, with an empty kind, instead of failing the whole list. | must | existing | `app/strategies.py:472-492` (`_class_facts`, `_describe`) |
| REQ-STRAT-CAT-16 | Every catalog entry shows its required history in bars, so the lab and Studio warn before a run on too short a window. | should | partial | `required_history_bars` exists (`base.py:75`); the warning lives in lab preflight, not checked for Studio drafts in this pass. |
| REQ-STRAT-CAT-17 | `investments_swing` turns every testable rule of the owner's playbook into a parameter or setup that is on by default when the playbook makes it a rule and can be switched off, and its doc maps every rule id to code or to the reason it is left out. | must | partial | `src/stonks/strategies/examples/investments_swing.py`, `src/stonks/strategies/examples/_swing_setups/`, `docs/strategies/investments-swing.md` (traceability); `tests/unit/test_investments_swing_playbook.py` |
| REQ-STRAT-CAT-18 | `investments_swing` with `rule_preset=classic` reproduces the behaviour before the full playbook extension exactly, checked by the unchanged classic golden backtest. | must | existing | `src/stonks/strategies/examples/_swing_presets.py`, `tests/unit/test_investments_swing_golden.py`, `tests/fixtures/strategies/investments_swing_golden.json` |
| REQ-STRAT-CAT-19 | A stored `investments_swing` parameter set with exactly the pre-extension names loads as `classic`, and any other set without `rule_preset` gets the playbook defaults for what it leaves out. Under `playbook` an explicit value always wins, so each new rule can be switched off alone; `classic` forces every new rule off. | must | existing | `src/stonks/strategies/examples/_swing_presets.py` (`migrate_preset`), `tests/unit/test_investments_swing_presets.py`, `tests/fixtures/strategies/investments_swing_params_v1.json` |
| REQ-STRAT-CAT-20 | One S&P 500 `investments_swing` backtest with the playbook defaults takes at most 1.5 times the classic time, and the classic time stays within 5% of the release before the extension. | should | partial | Coarse guard `tests/unit/test_investments_swing_speed.py` (at most 2 times on the golden lake); the S&P benchmark is run by hand before a release |

## 2. Wrappers (WRAP)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-WRAP-1 | A wrapper (macro regime, feature regime, last trade, regime, trailing stop, latent regime) composes around any catalogued strategy through `inner_class_path` and `inner_params`. | must | existing | `lab/catalog.py:41-48`, `strategies/_wrapping.py`, tests `test_macro_regime_filter.py`, `test_regime_filter.py`, `test_latent_regime.py`, `test_feature_regime.py` |
| REQ-STRAT-WRAP-2 | A wrapper saves its inner strategy's fitted state under `inner/` and restores it on load. | must | existing | `_wrapping.py:28` (`INNER_DIR`), `_wrapping.py:84`, `_wrapping.py:193` |
| REQ-STRAT-WRAP-3 | A wrapper retrains when its inner strategy does or when it fits its own model. | must | existing | `docs/model-lifecycle.md` "Which strategies retrain", `tests/unit/test_strategy_retrainable.py` |
| REQ-STRAT-WRAP-4 | A regime filter only gates new buys and never adds exposure. | must | partial | P34 and P28 state it; no property test for wrappers seen (P48 asks for one). |
| REQ-STRAT-WRAP-5 | Wrappers nest at most a fixed depth (default 3), and a deeper nest or a wrapper that names itself is refused with a plain message. | should | new | Never-stall bar; no depth or cycle check in `_wrapping.py` (grep for depth/nest finds none) |
| REQ-STRAT-WRAP-6 | The console's strategy page shows the wrapper chain in words ("Momentum, only when the market is above its 200-day average"). | could | new | PRODUCT.md principle 5 |

## 3. Strategy Studio: rule drafts (STUDIO)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-STUDIO-1 | A trader can create, rename, edit and delete a rule draft, and only the owner or an admin can see or change it (another user gets 404). | must | existing | `app/studio.py:299-379`, `api/routers/studio.py:59-64`, `tests/integration/app/test_studio.py:156`, `tests/integration/app/multiuser/test_security_fixes.py` |
| REQ-STRAT-STUDIO-2 | A rule spec is pure data from a closed indicator set and is never evaluated as code. | must | existing | `strategies/rules/spec.py:1-11`, `spec.py:151-181`, `tests/unit/test_rule_spec.py` |
| REQ-STRAT-STUDIO-3 | A spec is bounded (32 indicators, 256 nodes, depth 16, periods up to 1000), so evaluating it cannot run away. | must | existing | `spec.py:33-35`, `spec.py:298-310` |
| REQ-STRAT-STUDIO-4 | Validation errors come back with a dotted path so the console points at the field. | must | existing | `spec.py:8-10`, `app/studio.py:829`, `tests/e2e/test_journeys_build_and_research.py:214` |
| REQ-STRAT-STUDIO-5 | A draft may hold an unfinished spec, and only validate, backtest, lab run and register require a valid one. | must | existing | `tests/integration/app/test_studio.py:180` |
| REQ-STRAT-STUDIO-6 | Validate smoke-runs the rule on sample data, or on lake tickers when given, and reports evaluations and signals. | must | existing | `app/studio.py:381-405`, `test_studio.py:198`, `test_studio.py:208` |
| REQ-STRAT-STUDIO-7 | A draft backtest runs through the same lab backtest path with costs on by default. | must | existing | `app/studio.py:408-430`, `test_studio.py:222`, P18 |
| REQ-STRAT-STUDIO-8 | A draft lab run runs tune, fit, the survival suite and the verdict through the same lab path, checks the embargo against the window, and can be cancelled. | must | existing | `app/studio.py:251-265`, `app/studio.py:274`, `test_studio.py:125`, `test_studio.py:259` |
| REQ-STRAT-STUDIO-9 | A lab run that registers needs `strategy.promote`. | must | existing | `api/routers/studio.py:209-210` |
| REQ-STRAT-STUDIO-10 | A draft registers at most once, even when a lab run and a direct register race. | must | existing | `app/studio.py:571-594` (guarded claim), `test_studio.py:239` |
| REQ-STRAT-STUDIO-11 | Putting a draft on trial lands it in `shadow`, and later edits to the draft never change the registered strategy. | must | existing | `app/studio.py:455-468`, `docs/ui.md` "Build a strategy (Studio)", `web/src/app/pages/studio/draft-ship.spec.ts:69` |
| REQ-STRAT-STUDIO-12 | The owner of a draft (a trader) can put it on trial (`strategy.trial`), and approving or stepping back needs `strategy.promote`. | must | existing | `api/routers/studio.py:221` (`STRATEGY_TRIAL`), `:234`, `:258` (`STRATEGY_PROMOTE`), `auth/policy.py:88-89`, `draft-ship.spec.ts:184` |
| REQ-STRAT-STUDIO-13 | Put on trial straight from Build or Test, without a lab run, states before confirming that approval will need a lab run with the promotion suite, because the strategy has no survival reports. | must | partial | Confirmed: `app/studio.py:455-468` (`register_draft`, docstring "no survival reports") passes `[]`, so the go-live `survival` check always fails (`production/golive.py:470`); no such warning seen in `draft-ship`. |
| REQ-STRAT-STUDIO-14 | Edits save on their own, and a save that fails keeps the edit and says so with Retry. | must | partial | Autosave exists (`docs/ui.md` Studio, `draft-ship.spec.ts:96`); a failed-save state was not seen in this pass. |
| REQ-STRAT-STUDIO-15 | Studio offers starting templates (SMA trend, RSI mean reversion, Donchian breakout). | should | existing | `strategies/rules/templates.py:29-84`, `test_studio.py:138` |
| REQ-STRAT-STUDIO-16 | A backtest with no trades says so in one line and suggests what to try. | should | partial | Doc only: `docs/ui.md` "Build a strategy (Studio)"; no test read. |
| REQ-STRAT-STUDIO-17 | The rule builder works on a 375px phone, with 44px targets and no sideways scroll. | must | existing | `tests/e2e/test_journeys_build_and_research.py:14`, `:88`; `condition-editor.scss:17-61` (container queries, `--touch-min`) |
| REQ-STRAT-STUDIO-18 | A draft keeps a revision history, and the owner can view and restore an earlier revision. | should | new | No history column in `strategy_drafts` (`migrations_sqlite/005_strategy_drafts.sql`); FINRA 15-09 change tracking |
| REQ-STRAT-STUDIO-19 | A trader can duplicate a draft, or start a new draft from a registered rule strategy, and the copy is named "Copy of ...". | should | new | Composer editor practice (URL above); no duplicate in `app/studio.py` |
| REQ-STRAT-STUDIO-20 | A trader can mark up to 3 indicator periods or thresholds as tunable with ranges, and the draft lab run tunes them and counts every trial. | should | new | `strategies/rule_based.py:99-110` has one non-tunable `spec` param, so a rule lab run tunes nothing; P2, P4; Owner STRAT6: cap of 3 confirmed (2026-12-06) |
| REQ-STRAT-STUDIO-21 | The rule builder can gate entries on a market regime (a reference ticker above its average, VIX level) through the same seam as the regime wrappers. | should | new | P34; spec has no regime operand (`spec.py:151-181`) |
| REQ-STRAT-STUDIO-22 | The rule builder offers point in time fundamentals (value, quality) as indicators. | could | new | P12; `quality_value` strategy shows the need |
| REQ-STRAT-STUDIO-23 | The Studio asks for a hypothesis sentence before the first lab run of a draft, and stores it on the registered strategy's card. | must | new | P1; RuleSpec has `description` (`spec.py:300`) but no hypothesis, so `_promotion_warnings` (`app/strategies.py:448`) fires for every Studio strategy |
| REQ-STRAT-STUDIO-24 | The draft page compares its backtest with buy and hold of a benchmark and of the equal-weight universe. | should | partial | P15; the lab result has it, not verified on the draft Test tab in this pass |
| REQ-STRAT-STUDIO-25 | A trader can see two backtests of the same draft side by side (return, Sharpe with trial count, worst drop). | could | new | Composer backtest compare (URL above), P2 |

## 4. Strategy Studio: code strategies (CODE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-CODE-1 | Code strategies are off unless `[api] allow_code_strategies = true` (in TOML or as the admin's console override, read on every use with no restart), and every code operation is refused with 403 before any file is written or imported. | must | existing | `app/studio.py:11-31`, `app/studio.py:531-536`, `test_studio.py:322`, `:328`, `test_studio_api.py:204` |
| REQ-STRAT-CODE-2 | Any trader may add code drafts once code strategies are turned on (REQ-STRAT-CODE-1), and every code draft runs only in the sandbox of REQ-STRAT-CODE-7. | must | existing | `auth/policy.py` (`strategy.code` for traders), `api/routers/studio.py` (`_guard_code`), `app/studio.py` (`_import_user_class` loads through `load_user_strategy`), `tests/integration/app/test_api_permissions.py::test_any_trader_may_write_a_code_draft_once_code_strategies_are_on`, `test_studio.py::test_a_code_strategy_class_is_a_sandbox_proxy`; Owner STRAT7 (2026-12-06) |
| REQ-STRAT-CODE-3 | Code is written content-addressed, imported only from that path under its own namespace, and never at server start. | must | existing | `app/studio.py:23-31`, `:692-737`, `test_studio.py:441` |
| REQ-STRAT-CODE-4 | A module must define exactly one `BaseStrategy` subclass that passes a smoke run before it can be backtested, lab-run or registered. | must | existing | `app/studio.py:32-35`, `:720`, `test_studio.py:430` |
| REQ-STRAT-CODE-5 | A queued code job re-checks the flag when it starts. | must | existing | `test_studio.py:354` |
| REQ-STRAT-CODE-6 | A code smoke run, backtest or lab run that passes a time limit (default 60 s for the smoke run) is stopped and reported, and the server stays responsive. | must | partial: each call (a score, a decision, a smoke step) is stopped at `[sandbox] call_timeout_seconds` (60 s) and fails with a reason, but there is no total limit for a whole smoke run, backtest or lab run yet | `sandbox/process.py` (`SubprocessSession.call`), `tests/integration/test_sandbox_escapes.py::test_a_runaway_loop_is_stopped_at_its_time_limit`; never-stall bar |
| REQ-STRAT-CODE-7 | Every code strategy runs in a locked-down sandbox subprocess: none of the server's secrets in its environment, no network, a read-only view of the data it needs, and CPU, memory and time limits, so one person's code cannot read another's data or stall the server. | must | existing | `src/stonks/sandbox/` (`CodeSandbox` seam, `SubprocessSandbox`, `guard.py`, `strategy.py`), `[sandbox]` in `config/default.toml`, `tests/integration/test_sandbox_escapes.py` (network, secrets, file reads and writes, processes, ctypes, gc, patching the guard, the data handle, a runaway loop, memory; Windows and Linux CI), docs/security.md#code-strategies; Owner STRAT7 (2026-12-06) |
| REQ-STRAT-CODE-8 | Turning code strategies on in the console shows the risk in one line and is logged as a config intervention with a reason. | should | partial: the switch is a console setting (`api.allow_code_strategies`, admin with a fresh second factor) whose help names the sandbox, and each change lands in `audit_log` with the old value, the new value and the reason; `record_intervention` is not wired to it yet | `config_overrides/catalog.py` (`_STUDIO`), `tests/unit/test_code_strategy_switch.py`, `tests/integration/app/test_studio_wiring.py::test_the_console_switch_opens_code_strategies_without_a_restart`, `record_intervention` (`registry/store.py:217`). P41 |
| REQ-STRAT-CODE-9 | While code strategies are on, the assistant may write a Python strategy draft: it reads `get_studio_capabilities`, a code draft is shown to the person and saved only if they confirm, and its test runs in the sandbox. | should | existing | `assistant/prompt.py`, `assistant/catalog.py` (`runs_without_asking`), `mcp/tools/studio.py`, `tests/unit/assistant/test_code_draft_prompt.py`, `tests/integration/app/multiuser/test_assistant_code_drafts.py`, `tests/unit/assistant/test_safety.py::test_these_writes_never_run_without_asking` |

## 5. Registry and status governance (REG)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-REG-1 | Registering a strategy stores its class path, params, fitted state and survival reports, and lands it in `shadow`. | must | existing | `registry/store.py:97-156`, `tests/integration/test_registry.py` |
| REQ-STRAT-REG-2 | A strategy id that already exists is refused before any artifact file is written. | must | existing | `registry/store.py:104-106` |
| REQ-STRAT-REG-3 | Artifact paths are stored relative, so a restore into another data folder still finds the bundle. | must | existing | `registry/store.py:341-354`, `tests/integration/test_registry_artifact_paths.py` |
| REQ-STRAT-REG-4 | `set_status` is the only writer of `strategies.status`, and a database trigger refuses any status write without a matching audit row. | must | existing | `registry/store.py:158-215`, `migrations_sqlite/009_status_changes.sql` (`strategies_status_audited`), `test_registry_governance.py:299` |
| REQ-STRAT-REG-5 | Every status change writes exactly one append-only `status_changes` row with actor, reason, override flag and the go-live report, in the same transaction. | must | existing | `registry/store.py:186-198`, `009_status_changes.sql` triggers, `test_registry_governance.py:218`, `:239`, `:248` |
| REQ-STRAT-REG-6 | A move to `shadow` or `retired` needs a reason, and an empty reason is refused. | must | existing | `registry/store.py:388-389`, `test_registry_governance.py:160`, P41 |
| REQ-STRAT-REG-7 | The audit actor is always the signed-in caller, and a client-sent actor is ignored. | must | existing | `api/routers/strategies.py:88-104`, `test_governance_wiring.py:13` |
| REQ-STRAT-REG-8 | A strategy leaving `active` pauses its running approve and auto subscriptions in the same transaction, and their owners are told. | must | existing | `registry/store.py:208-214`, `production/auto_pause.py:149-161` |
| REQ-STRAT-REG-9 | Setting the current status again changes nothing and logs nothing. | should | existing | `registry/store.py:181-182`, `test_registry_governance.py:212` |
| REQ-STRAT-REG-10 | Non-status interventions (risk reset, manual order, config change) are logged with actor and reason. | must | existing | `registry/store.py:217-244`, `test_registry_governance.py:258` |
| REQ-STRAT-REG-11 | A registered strategy's params never change: a new param set is a new strategy id. | must | existing | `docs/model-lifecycle.md` "Versions under one strategy id"; no params update path in `registry/store.py` |
| REQ-STRAT-REG-12 | A registered strategy can never be deleted, only retired, and its artifacts and history stay readable. | must | existing | No delete in `registry/store.py`; `status_changes` append-only. SR 11-7 (decommissioned models stay in inventory) |
| REQ-STRAT-REG-13 | The strategy list, detail and status history are readable by every signed-in role; every status change on the strategies routes needs `strategy.promote` (admin); the only trader path is a Studio draft owner putting their own draft on trial (`strategy.trial`, REQ-STRAT-STUDIO-12). | must | existing | `api/routers/strategies.py:26` (`_promote`), `auth/policy.py:88-89`, `tests/integration/app/test_api_permissions.py` |
| REQ-STRAT-REG-14 | CLI, REST, MCP and Studio all change status through one service function. | must | existing | `app/strategies.py:349-416` (`change_status`), `app/studio.py:596-629`, `test_strategy_governance.py:119` |
| REQ-STRAT-REG-15 | MCP status tools need `confirm`, and the assistant never gets promote, shadow, retire, swap or reject. | must | existing | `mcp/tools/guarded.py:62-89`, `assistant/catalog.py:171-183`, `tests/integration/app/test_mcp_governance.py` |
| REQ-STRAT-REG-16 | Each registered strategy records who created it (user id, or `lab`, `studio`, `starter`), and the list can filter by creator. | should | new | `strategies` table has no owner (`migrations_sqlite/001_init.sql`, `010_accounts.sql:3` keeps the catalog global); SR 11-7 model ownership |
| REQ-STRAT-REG-17 | Each registered strategy records the code identity it was registered with (git sha and code hash, or the code file hash for a user strategy). | should | partial | Lab registrations carry the manifest in `meta.json` (`registry/artifact.py:50-53`, P46); a Studio direct register has no manifest. FINRA 15-09 |
| REQ-STRAT-REG-18 | Loading an artifact checks a stored hash of its files and refuses a changed bundle with a plain message. | could | new | No checksum in `registry/artifact.py`; SR 11-7 controls over model change |
| REQ-STRAT-REG-19 | Approving a strategy by someone other than its creator is the default. When the install has one admin, that admin may approve their own strategy by typing a reason that is stored and audited as a self-approval. | should | new | SR 11-7 and SR 26-2 effective challenge; owner to confirm (single-admin setups); Owner STRAT4 (2026-12-06) |

## 6. Go-live check and promotion (GATE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-GATE-1 | A promotion to `active` needs a passing go-live check or an override with a reason of at least 20 characters. | must | existing | `registry/store.py:36`, `:378-435`, `test_registry_governance.py:94-152`, `test_governance_wiring.py:30` |
| REQ-STRAT-GATE-2 | A go-live report counts only for the strategy it names and the status it was evaluated in. | must | existing | `registry/store.py:394-412`, `test_registry_governance.py:110`, `:325`, `:340` |
| REQ-STRAT-GATE-3 | The go-live check covers status, minimum days (63 or MinTRL, capped at 252), max drawdown 15%, drift from the backtest 10%, 20 trades, and every survival report passed. | must | existing | `production/golive.py:318-341`, `config.py:383-408`, `config/default.toml:639-659`, `tests/unit/test_golive.py`, P39 |
| REQ-STRAT-GATE-4 | With incubation on (default), the check adds the Monte Carlo band, the quit rule, the promotion preset, non-zero costs, a recorded hypothesis and backtest trades. | must | existing | `production/golive.py:98-121`, `:331-340`, `tests/unit/test_golive_incubation.py`, P38, P39, P19 |
| REQ-STRAT-GATE-5 | A shorting strategy must also show a realistic borrow fee and survive three times it. | must | existing | `production/golive.py:45-51`, `:650`, `tests/unit/test_golive_shorts.py` |
| REQ-STRAT-GATE-6 | Missing data never passes a check. | must | existing | `production/golive.py:24-26`, `test_golive.py` |
| REQ-STRAT-GATE-7 | The check only reports and never changes a status. | must | existing | `production/golive.py:61-62` |
| REQ-STRAT-GATE-8 | A refused promotion returns 409 with each failing check's name, value and limit. | must | existing | `app/strategies.py:51-70`, `:404-407`, `test_governance_wiring.py:40` |
| REQ-STRAT-GATE-9 | The promotion dialog shows the verdict and failing checks, asks for the typed id, and offers Override only after a refusal, with a 20 character reason and the typed word `override`. | must | existing | `docs/ui.md` "Status changes need a reason", `tests/e2e/test_journeys_strategies.py:221` |
| REQ-STRAT-GATE-10 | Promotion warns when the hypothesis card is empty. | must | existing | `app/strategies.py:412-414`, `:448-454`, `test_strategy_governance.py:137`, P1 |
| REQ-STRAT-GATE-11 | Promoting subscribes `pf_default` to the strategy in the same transaction. | must | existing | `app/strategies.py` promotion calls `ensure_default_subscription`, `accounts/default_book.py` (always paper); `tests/integration/app/test_default_book.py`; Owner STRAT2 (2026-12-06) |
| REQ-STRAT-GATE-12 | The promotion dialog lists every portfolio that will trade the strategy after approval, each with its PAPER or LIVE stamp and follow mode, before the person confirms. | must | new | Confirmed: `accounts/default_book.py:32-35` (`default_mode`) returns `auto` for any non-simulated broker, so promotion subscribes `pf_default` in `auto` at an external broker, so one approval can start real-money trading; PRODUCT.md principle 1 |
| REQ-STRAT-GATE-13 | Promoting a strategy needs a fresh second factor on the server, whatever mode its follows start in. | must | existing | `POST /api/strategies/{id}/promote` needs `strategy.go_live` (`src/stonks/auth/policy.py`, `step_up=True`), so a token or a stale session gets 403 `step_up_required` (`src/stonks/api/routers/strategies.py`); the MCP `promote_strategy` and `enable_draft` tools preview and refuse to apply (`src/stonks/mcp/tools/common.py` `step_up_refusal`); `tests/integration/app/test_go_live_step_up.py`, `tests/integration/app/test_mcp_governance.py`; Owner STRAT3 (2026-12-06) |
| REQ-STRAT-GATE-14 | The go-live checklist shows trial count, deflated Sharpe, PBO, benchmark excess, premortem and minimum capital beside the verdict without changing it. | should | existing | `production/golive.py:53-59`, `:344` (`promotion_checklist`), P2, P3 |
| REQ-STRAT-GATE-15 | The promotion preset includes the pool correlation test, so a strategy that adds no breadth fails the gate unless overridden. | should | partial | P17: `pool_correlation` exists but is opt in and not in a preset (`docs/principles.md` P17) |
| REQ-STRAT-GATE-16 | The go-live check shows whether the strategy has been seen through at least one crisis window in its backtest, and says so when data does not allow it. | should | new | P35 |
| REQ-STRAT-GATE-17 | An active strategy's go-live P&L comes from its own sleeve, not from the shared default book. | should | partial | `production/golive.py:15-19`: P&L checks of an active strategy describe the combined book; trades are per strategy |
| REQ-STRAT-GATE-18 | Promotion subscribes `pf_default` in paper mode only, at every broker; switching that follow to approve or auto is a separate step by the portfolio owner with its own checks. | must | existing | `accounts/default_book.py` `ensure_default_subscription` (paper only, no broker-based mode); the tick no longer realigns the row; `tests/integration/app/test_default_book.py::test_promotion_on_an_external_broker_still_subscribes_in_paper`, `tests/integration/test_production_tick_alpaca.py::test_gate18_the_system_paper_row_stays_paper_at_an_external_broker`; Owner STRAT2 (2026-12-06) |

## 7. Model lifecycle (MODEL)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-MODEL-1 | Each fit of a learning strategy is a numbered version under one strategy id with status live, candidate, archived, rejected or failed. | must | existing | `registry/versions.py:62-80`, `docs/model-lifecycle.md`, `tests/integration/test_model_versions.py:79` |
| REQ-STRAT-MODEL-2 | Version 1 is the registered fit, recorded as live the first time versions are asked for. | must | existing | `registry/versions.py:196-222`, `test_model_versions.py:79` |
| REQ-STRAT-MODEL-3 | The `model_retrain` job refits every retrainable `active` or `shadow` strategy weekly (Saturday 06:00 UTC) on the last 730 days up to the day before the fire date. | must | existing | `lifecycle/retrain.py:128-205`, `config/default.toml:661-668`, `tests/integration/test_lifecycle_retrain.py`, P12 |
| REQ-STRAT-MODEL-4 | A retrain on a stored universe refits on that universe's point in time members over the new window, delisted names included. | must | existing | `lifecycle/retrain.py:160-170`, `:261`, P14 |
| REQ-STRAT-MODEL-5 | A strategy fitted within 5 days is skipped unless forced, and a retired one is never refit. | must | existing | `lifecycle/retrain.py:222-246` |
| REQ-STRAT-MODEL-6 | A fit that raises is kept as a failed version with its error, and the other fits continue. | must | existing | `registry/versions.py:269`, `test_model_versions.py:165` |
| REQ-STRAT-MODEL-7 | A newer candidate replaces the older one. | must | existing | `test_model_versions.py:96` |
| REQ-STRAT-MODEL-8 | While a candidate exists, each tick runs the candidate and live versions as model books on an in-memory simulated broker that the real ledger never sees. | must | existing | `docs/model-lifecycle.md` "Model books", `production/version_books.py`, `tests/integration/test_version_books.py` |
| REQ-STRAT-MODEL-9 | A swap needs a passing check (candidate status, 20 days, drawdown 25%, a paired HAC t-test against live) or an override with a 20 character reason. | must | existing | `lifecycle/check.py:91-207`, `registry/versions.py:302-363`, `test_model_versions.py:107`, `tests/unit/test_lifecycle_swap_paired.py` |
| REQ-STRAT-MODEL-10 | A retired strategy never swaps. | must | existing | `test_model_versions.py:145` |
| REQ-STRAT-MODEL-11 | Every version change writes an append-only event first, and triggers refuse a live version or artifact path that did not come through a logged swap. | must | existing | `migrations_sqlite/032_model_versions.sql:58-105`, `test_model_versions.py:181` |
| REQ-STRAT-MODEL-12 | A model whose feature names or order differ from the code refuses to load, and the `feature_drift` hook warns when live features drift. | must | existing | `docs/model-lifecycle.md`, `production/hooks/feature_drift.py`, `config/default.toml:184` |
| REQ-STRAT-MODEL-13 | Live and candidate probability forecasts are stored and scored (Brier, skill, ECE, reliability bins) once their horizon has passed. | should | existing | `lifecycle/calibration.py:53-232`, `tests/unit/test_lifecycle_calibration.py`, `model-versions-panel.spec.ts:124` |
| REQ-STRAT-MODEL-14 | Swap and reject need `strategy.promote`, retrain needs `lab.run`, and a trader sees the check with the buttons off and a note. | must | existing | `api/routers/model_versions.py:79-137`, `model-versions-panel.spec.ts:224` |
| REQ-STRAT-MODEL-15 | Swap needs a fresh second factor on the server, not only in the console. | must | existing | Swap needs `strategy.go_live` with step-up on the server (`src/stonks/api/routers/model_versions.py`); the MCP swap tool previews and refuses to apply, pointing at the web app (`src/stonks/mcp/tools/model_versions.py`); `tests/integration/app/test_go_live_step_up.py`, `tests/integration/app/test_mcp_model_versions.py`; Owner STRAT3 (2026-12-06) |
| REQ-STRAT-MODEL-16 | Each version records the data fingerprint and code identity of its fit, so a swap can be traced to the data and code that made it. | should | new | No fingerprint in `lifecycle/retrain.py` or `registry/versions.py`; P46; MLflow lineage |
| REQ-STRAT-MODEL-17 | Each fit has a time limit (default 30 min), and a fit past it is stopped and recorded as failed with "timed out". | must | new | No timeout in `lifecycle/retrain.py:284-312`; never-stall bar |
| REQ-STRAT-MODEL-18 | A candidate older than a set age (default 60 days) without a swap or reject raises one alert to admins. | should | new | SR 26-2 ongoing monitoring |
| REQ-STRAT-MODEL-19 | An admin can roll back to the previous archived version through the same logged swap. | should | new | MLflow aliases; `docs/model-lifecycle.md` state diagram has no archived to live path |

## 8. Ongoing monitoring and review (MON)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-MON-1 | Live drawdown beyond 1.5 times the backtest drawdown or the Monte Carlo p95 raises an alert, and moves the strategy to `shadow` when `auto_demote` is on. | must | existing | `production/quit_rule.py:17`, `:64-68`, `:256-300`, `config/default.toml:150`, P38 |
| REQ-STRAT-MON-2 | An automatic demotion is logged with actor `system` and the breach as the reason, and a failed demotion is logged and the admins are still alerted. | must | existing | `production/quit_rule.py:54` (`SYSTEM_ACTOR = "system"`), `:296-303` (`set_status(..., actor=SYSTEM_ACTOR, reason=_reason(check))`, failure logged), P41 |
| REQ-STRAT-MON-3 | `stonks lab verify` reruns a stored lab result and reports drift and restatements. | should | existing | CLAUDE.md commands, `src/stonks/app/lab_verify.py` |
| REQ-STRAT-MON-4 | Every active strategy carries a next review date (default 90 days after approval or last review), and a passed date shows "Review due" on its page and in the review queue and sends one alert to admins; a missed review never pauses trading. | should | existing | `src/stonks/registry/reviews.py`, `POST /api/strategies/{id}/review`, scheduler job `strategy_reviews`, `web/src/app/pages/strategies/strategy-detail.page.html` (Periodic review), `tests/unit/test_lab_fairness_and_alerts.py`. SR 11-7; Owner STRAT5 (2026-12-06) |
| REQ-STRAT-MON-5 | An admin can record a periodic review (passed, watch, retire) with a reason, logged as an intervention. | should | new | SR 26-2; `record_intervention` kinds lack `review` (`registry/store.py:38`) |
| REQ-STRAT-MON-6 | For the first 10 trading days after approval, every fill and every risk-rule hit of that strategy also notifies the approving admin. | could | new | FINRA 15-09 (closer monitoring when new code goes live) |
| REQ-STRAT-MON-7 | `auto_demote` is on by default for a strategy followed in auto at a real-money portfolio and off for paper-only strategies, and the strategy page states the setting next to the quit threshold. | should | existing | `production/quit_rule.py` `auto_demotes`, `followed_with_real_money` (`auto_demote` unset = real money only); `app/strategies.py` `QuitRuleView`; console strategy page About: Stop point, Auto-demote; `tests/integration/test_quit_rule.py` (mon7), `tests/integration/app/test_strategy_governance.py::test_mon7_the_detail_states_the_quit_limit_and_auto_demote`; P38; Owner STRAT8 (2026-12-06) |

## 9. Inventory and documentation (INV)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-INV-1 | One strategies page lists every registered strategy with status, kind, trial return, worst drop, days on trial and follow mode, with counts per status. | must | existing | `api/routers/strategies.py:29-46`, `docs/ui.md` "Research pages", `test_journeys_strategies.py:66` |
| REQ-STRAT-INV-2 | The leaderboard compares every strategy's verdict, status and trial figures side by side. | should | existing | `app/leaderboard.py:62-227`, `docs/ui.md` "Judging a strategy" |
| REQ-STRAT-INV-3 | Each strategy has a printable tear sheet for every status. | should | existing | `api/routers/strategies.py:80-85`, `docs/ui.md` "Never empty" |
| REQ-STRAT-INV-4 | Each strategy's Details tab shows why it should work, its params, robustness tests and its lab provenance (lab run id, trial count, hypothesis, premortem). | must | partial | Tab exists (`strategy-detail.page.ts:81`); provenance keys live in `meta.json` (`registry/artifact.py:50-53`), shown in this tab not verified. |
| REQ-STRAT-INV-5 | Each strategy's card has a "Known limits" list (asset classes, horizon, regimes where it fails, minimum capital), filled from the hypothesis card and premortem, and an empty list shows "No limits recorded". | should | partial | Premortem exists in lab meta; no structured limits field. SR 11-7 (model limitations) |
| REQ-STRAT-INV-6 | An admin can export the inventory (id, name, class, status, creator, approved by, approval date, last review, next review, current model version) as CSV. | could | new | FDIC module inventory fields |
| REQ-STRAT-INV-7 | Each strategy carries a materiality tier (research only, paper, real money) derived from its subscriptions, which sets its review frequency. | could | new | SR 26-2 risk-based approach |
| REQ-STRAT-INV-8 | The leaderboard sorts by verdict by default and never by return alone. Every return carries its source (Backtest, Paper, Live), its period and the number of trials behind it. No badge such as "top" or "best" is shown. | must | new | Leaderboard exists (`src/stonks/app/leaderboard.py:62-227`). Source: Intent review: Intent anti-pattern catalog (social proof), P2 |

## 10. Console, roles and paper vs live (UI)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-UI-1 | The strategy page has Overview, Results, Review, Details and Model versions tabs, and the tab is kept in the address. | must | existing | `strategy-detail.page.ts:81-331` |
| REQ-STRAT-UI-2 | The header offers one forward step (Put on trial, Approve, or Override), and Back on trial and Retire are quiet buttons on the Review tab, never red. | must | existing | `strategy-detail.page.ts:98-125`, `draft-ship.spec.ts:142` |
| REQ-STRAT-UI-3 | The console hides or disables actions the role may not take and shows "Admins only." after a disabled action. | must | existing | `docs/ui.md` "Permissions", `draft-ship.spec.ts:174`, `:196` |
| REQ-STRAT-UI-4 | The strategy page shows the PAPER or LIVE stamp under the name, and a LIVE stamp appears only at a real-money portfolio. | must | partial | Doc only: `docs/ui.md` "Research pages", PRODUCT.md Brand Commitments; no test read that asserts the LIVE case. |
| REQ-STRAT-UI-5 | Strategy and Studio pages pass the phone e2e journeys at 375px. | must | existing | `tests/e2e/test_journeys_strategies.py`, `tests/e2e/test_journeys_build_and_research.py:14` |
| REQ-STRAT-UI-6 | Phone rows on Strategies show name, kind, status and follow, with return and trend line on the right. | must | partial | Doc only: `docs/ui.md` "Research pages"; the 375px journey (UI-5) covers the page, not these fields. |
| REQ-STRAT-UI-7 | The Model versions tab shows only to roles that can run the lab, and `/ops/models` only to admins. | must | existing | `strategy-detail.page.ts:321`, `docs/ui.md` "Model versions (22.6)" |
| REQ-STRAT-UI-8 | A viewer sees strategies, results and status history but no Studio entry points that would fail. | must | partial | Reads are open to all roles (`api/routers/strategies.py`); Studio create needs `lab.run` (`api/routers/studio.py:115`); a viewer journey for Studio not seen in e2e. |
| REQ-STRAT-UI-9 | Every status chip uses the console words (On trial, Approved, Retired) in all four front ends, and the API returns both the code and the label. | should | partial | Console maps the words (`strategy-format.ts`); API and MCP return `shadow` and `active` only. PRODUCT.md principle 5 |
| REQ-STRAT-UI-10 | Strategies, strategy detail (every tab), tear sheet, model views and Studio have no axe violations for admin and trader at phone and desktop widths. | must | existing | `tests/e2e/test_accessibility.py:20-83` (`/strategies`, views, detail, `?tab=versions`, `/studio`), `:130` |
| REQ-STRAT-UI-11 | The rule builder and promotion dialog work by keyboard alone: every control is reachable by Tab, the dialog traps focus and returns it on close, and Escape cancels without changing anything. | must | partial | Axe covers markup (UI-10); no keyboard journey read for the condition editor or the promotion dialog. WCAG 2.2 2.1.1, 2.4.3 |
| REQ-STRAT-UI-12 | Status chips and verdicts never rely on colour alone: each carries its word (On trial, Approved, Retired, Pass, Fail). | must | partial | Words exist (`strategy-format.ts`); no test read. WCAG 2.2 1.4.1 |
| REQ-STRAT-UI-13 | Chart figures on the strategy page (value curve, drawdown) have a text summary for screen readers (final return, worst drop, dates). | should | new | WCAG 2.2 1.1.1 |

## 11. Cross-cutting (XC)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-XC-1 | A strategy that raises on one ticker is logged and skipped for that ticker, and the tick, backtest and lab run continue. | must | partial | `tests/unit/test_strategy_edge_cases.py`; ticker-level soft fail is a CLAUDE.md rule, the ranker path not read in this pass. |
| REQ-STRAT-XC-2 | Every Studio, registry and lifecycle error reaches the user as one plain sentence, and the raw error goes to admins only. | must | partial | CLAUDE.md "Error columns"; `PromotionRefusedError` is plain (`app/strategies.py:51`); Studio job errors not checked. |
| REQ-STRAT-XC-3 | No strategy, wrapper, rule or retrain reads data dated after its decision or train end. | must | existing | `tests/unit/test_strategy_lookahead.py`, `lifecycle/retrain.py:146` (`start = as_of - lookback`), P12 |
| REQ-STRAT-XC-4 | Strategy metadata, rule specs and version records use domain words and normalized literals, never vendor field names. | must | existing | `base.py:44-66` (Literal sets), `spec.py:41-42`; CLAUDE.md vendor-agnostic rule |
| REQ-STRAT-XC-5 | Every long action in this area (validate on lake, backtest, lab run, retrain) runs as a job with progress, can be cancelled, and survives a page reload. | must | existing | Studio lab run and code backtest jobs are cancellable (`app/studio.py` `StudioService.__init__`, the backtest stops within one bar); retrain uses a checkpoint (`lifecycle/retrain.py:141`). |
| REQ-STRAT-XC-6 | Every timestamp written by the registry is UTC ISO-8601 and comes from the injectable clock. | should | existing | `registry/store.py:356-359`, `registry/versions.py:496` |
| REQ-STRAT-XC-7 | A new strategy, wrapper, template or indicator kind is one new module with no central list edited. | should | partial | Strategies: yes (`lab/catalog.py`). Wrappers (`lab/catalog.py:41-48`), templates (`rules/templates.py`) and indicator kinds (`spec.py:151-181`) are hand lists. P43, P44 |

## 12. States: first use, empty, loading, partial, stale, error (STATE)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-STATE-1 | A first-time install has three starter strategies On trial and a small universe, so the Strategies page is never empty on day one. | must | existing | `src/stonks/app/starter.py:14` (`install_starters`), `stonks users bootstrap` installs them (CLAUDE.md), `stonks starter install` |
| REQ-STRAT-STATE-2 | With no registered strategy (starters declined or retired), Strategies shows one line saying what a strategy is and two actions: Build one in Studio, Install starters (admin only). | should | partial | `docs/ui.md` "Never empty" (doc only); starter install button for this case not seen |
| REQ-STRAT-STATE-3 | A trader with no drafts sees the three Studio templates as the empty state of `/studio`. | should | partial | Templates exist (`rules/templates.py:29-84`); empty-state wording not checked |
| REQ-STRAT-STATE-4 | A strategy On trial for fewer days than the go-live minimum shows "Day N of at least M" in place of return and Sharpe, never a misleading figure from a few days. | must | new | Go-live minimum days (`golive.py:318-341`); P39 |
| REQ-STRAT-STATE-5 | Every strategy figure carries its as-of time (last tick), and figures older than one trading day past the last expected tick show a Stale tag with the reason when known (tick failed, halt, data missing). | must | new | Never ambiguous bar; tick schedule (`scheduling/`) |
| REQ-STRAT-STATE-6 | While a list, detail tab or job result loads, the page shows a skeleton of the final layout within 100 ms and never a blank page; a load that fails shows one plain sentence and Retry, and keeps any data already on screen. | must | partial | Pattern stated in `docs/ui.md`; not checked per strategy tab |
| REQ-STRAT-STATE-7 | When one strategy's figures cannot be computed (missing artifact, failed backtest, class gone), the list and leaderboard still render every other row and mark that row "Figures unavailable" with the reason for admins. | must | partial | Class load covered (REQ-STRAT-CAT-15); missing artifact or figure failure not read |
| REQ-STRAT-STATE-8 | A Studio lab run, backtest or retrain job shows queued, running (with stage and percent), cancelled, failed (plain sentence plus Retry) and done states, and the same state is shown after a page reload or on another device. | must | partial | Nested job progress merged (#98, `0cb3c87b`); Studio job states per job kind not checked |
| REQ-STRAT-STATE-9 | After a successful status change the page shows the new status, the history row and who was notified, without a manual reload. | should | partial | `draft-ship.spec.ts:142` covers ship; notified list not shown |
| REQ-STRAT-STATE-10 | A strategy whose model version is a candidate shows "Candidate under test since D" on its header for roles that can see versions. | could | new | REQ-STRAT-MODEL-8 |

## 13. Limits, quotas and performance (LIM)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-LIM-1 | A draft name is 1 to 100 characters and code source at most 200,000 characters, and a longer one is refused with 422 naming the field. | must | existing | `app/studio.py:100` (`_MAX_SOURCE_CHARS`), `:151`, `:156`, `:176-178` |
| REQ-STRAT-LIM-2 | Validate on lake tickers takes at most 20 tickers. | must | existing | `app/studio.py:224` (`max_length=20`) |
| REQ-STRAT-LIM-3 | Retired 2026-12-06: no limit on drafts. Was: A user holds at most a set number of drafts (default 200), and creating one more is refused with a plain message that names the limit and suggests deleting old drafts. | goal | new | No per-user cap in `app/studio.py:299-379` (paginated list only); Owner STRAT11 (2026-12-06) |
| REQ-STRAT-LIM-4 | Retired 2026-12-06: no Studio job limit; the lab's per-person fairness cap (REQ-LAB-PAR-5) covers heavy jobs. Was: A user has at most a set number of Studio lab runs and backtests queued or running at once (default 2), and the next one queues with its place shown instead of failing. | goal | new | Heavy-job caps; LAB area owns the lab queue, this row covers Studio entry; Owner STRAT11 (2026-12-06) |
| REQ-STRAT-LIM-5 | Only one retrain of a given strategy runs at a time, and a second request (job or manual) returns the running job instead of starting another. | must | new | No per-strategy lock read in `lifecycle/retrain.py`; never-stall bar |
| REQ-STRAT-LIM-6 | Strategy list and history are paginated on the server, with a page size cap. | must | existing | `api/routers/strategies.py:32-39`, `:74-77` (`PageDep`, `page_of`), `app/studio.py:300-313` |
| REQ-STRAT-LIM-7 | With 500 registered strategies, the Strategies list API answers in under 500 ms at p95 and the page is usable in under 2 s on a mid-range phone over 4G. | should | new | No benchmark read; performance bar; Owner PERF: accepted, home PC, benchmark warns only (2026-12-06) |
| REQ-STRAT-LIM-8 | A strategy detail tab answers in under 1 s at p95 from cache, and a tab that must compute shows its skeleton (REQ-STRAT-STATE-6) and finishes in under 5 s or moves to a job. | should | new | No benchmark read; Owner PERF: accepted, home PC, benchmark warns only (2026-12-06) |
| REQ-STRAT-LIM-9 | A rule validate on sample data answers in under 2 s at p95, and a spec at the bounds of REQ-STRAT-STUDIO-3 evaluates one year of daily bars for 20 tickers in under 10 s. | should | new | Bounds in `spec.py:33-35`; no timing test read; Owner PERF: accepted, home PC, benchmark warns only (2026-12-06) |
| REQ-STRAT-LIM-10 | The registry and artifact store stay correct with 10,000 strategies and 100 model versions each (list, history and version reads under 1 s). | could | new | Scale assumption; no test read |

## 14. Security and privacy (SEC)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-SEC-1 | Every Studio, registry and model route checks the permission on the server, and a hidden console button is never the only guard. | must | existing | `auth/policy.py:80-104`, `api/routers/studio.py:59-275`, `api/routers/model_versions.py:83`, `:105`, `test_api_permissions.py` |
| REQ-STRAT-SEC-2 | An API token can call a strategy route only when its scope allows it (`lab` for trial and lab runs, `admin` for promote, swap and code). | must | existing | `auth/policy.py:85-90` (scopes per rule) |
| REQ-STRAT-SEC-3 | Promote, model swap and turning on code strategies require the same server step-up as `AUTO_ENABLE` and `ORDER_LIVE` whenever they can start or change real-money trading, and are refused for API tokens with 403 `step_up_required`. | must | existing | One permission `strategy.go_live` (admin, step-up) guards promote, model swap and turning on a Studio strategy (`src/stonks/auth/policy.py`, `src/stonks/api/routers/strategies.py`, `src/stonks/api/routers/model_versions.py`, `src/stonks/api/routers/studio.py`); `tests/integration/app/test_go_live_step_up.py` |
| REQ-STRAT-SEC-4 | A strategy id used in an artifact path is checked against a safe pattern (letters, digits, `_`, `-`, `.`, no `..` or separators) before any file is written. | must | new | No id pattern found in `registry/store.py`; verify with a test (ids from lab or Studio may already be generated safely) |
| REQ-STRAT-SEC-5 | Draft names, descriptions, hypothesis text and status reasons are shown as text, never as HTML, in the console, tear sheet and notifications. | must | partial | Angular escapes bindings by default; tear sheet HTML and Telegram or email templates not checked. OWASP XSS |
| REQ-STRAT-SEC-6 | Before a trader puts a draft on trial, the dialog states that the registered strategy (name, rules, results) becomes visible to every user of this install, because drafts are private but the registry is shared. | must | new | Drafts private (REQ-STRAT-STUDIO-1); registry global (`010_accounts.sql:3`) |
| REQ-STRAT-SEC-7 | Code draft source is readable only by admins, and is never sent to the assistant, logs or notifications. | must | partial | code source is shown to the draft's owner and admins only (`app/ownership.py`, `test_api_permissions.py::test_any_trader_may_write_a_code_draft_once_code_strategies_are_on`); traders write code drafts since STRAT7; log and assistant paths not checked |
| REQ-STRAT-SEC-8 | Raw errors from user code or fits (paths, stack traces) reach admins only, and the trader sees one plain sentence. | must | partial | Same rule as REQ-STRAT-XC-2; `*.error_detail` convention (CLAUDE.md) |
| REQ-STRAT-SEC-9 | A loaded artifact is never unpickled from a path outside `data/artifacts/<id>/`. | must | new | Relative paths (REQ-STRAT-REG-3); pickle risk with a changed bundle, pairs with REQ-STRAT-REG-18 |
| REQ-STRAT-SEC-10 | Strategy names and descriptions from other people are untrusted text: length-capped, escaped, and shown with "Built by another member". There is no listing approval: a registered strategy is visible to everyone once its author has seen the warning of REQ-STRAT-SEC-6, and any person can report it to admins. | should | new | Registry is global (`010_accounts.sql:3`). REQ-STRAT-SEC-6 only warns the author.. Source: Intent review: over-trust, abuse; Owner S9 (2026-12-06) |

## 15. Audit and history (AUD)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-AUD-1 | Draft create, rename, delete, put on trial and every code save write one `audit_log` row with actor, draft id and action (not the full spec). | should | new | No `audit_log` write found in `app/studio.py`; P41 |
| REQ-STRAT-AUD-2 | Status history, override reasons and go-live reports are kept for the life of the install and are never pruned by backup prune or cleanup jobs. | must | partial | Append-only triggers (`009_status_changes.sql`); retention under `stonks backup prune` not checked |
| REQ-STRAT-AUD-3 | The strategy page's history shows each change with time (in the viewer's time zone, UTC on hover), actor, from and to status, reason, and whether it was an override or automatic. | must | partial | History API exists (`api/routers/strategies.py:74-77`); field list in the console not checked |
| REQ-STRAT-AUD-4 | Model version events (retrain, candidate, swap, reject, failed) are listed on the Model versions tab with actor and reason, newest first. | should | partial | Events table (`032_model_versions.sql:58-105`); tab display not checked |
| REQ-STRAT-AUD-5 | An admin can export one strategy's full history (status changes, interventions, version events) as CSV or JSON. | could | new | FDIC inventory practice |

## 16. Interactions with other areas (XA)

| ID | Requirement | Priority | Status | Evidence / source |
|---|---|---|---|---|
| REQ-STRAT-XA-1 | A trader with no broker can follow an On trial or Approved strategy in `notify` mode and get its signals on Telegram or web push. | must | partial | No-broker path (owner decision); notify mode exists (`accounts/`); end-to-end journey from Studio to Telegram not read. PORTFOLIO and NOTIFY areas |
| REQ-STRAT-XA-2 | Retiring or demoting a strategy asks each portfolio owner who holds its positions what to do with them (hold or exit at the next tick). Positions are held until the owner answers, a reminder goes out after 3 days, and each answer is logged. | must | partial | Retiring is built: `accounts/retirement.py`, migration 071 `retirement_choices`, `production/tick.py` `_retired_exits` (held until answered, exit or keep), reminder hook `production/hooks/retirement_reminders.py`, API `/api/retirement-choices`, console Today card; `tests/integration/accounts/test_retirement_choices.py`, `tests/integration/test_tick_modes.py` (xa2). Gap: demotion back to On trial does not ask yet. Owner STRAT10 (2026-12-06) |
| REQ-STRAT-XA-3 | A status change notifies every subscriber of that strategy (any mode) once, with the new status and reason. | should | partial | Approve and auto owners told (`auto_pause.py:149-161`); paper and notify subscribers not seen |
| REQ-STRAT-XA-4 | A promotion while a global or portfolio halt is open shows the halt in the dialog and does not lift it. | should | new | Halts (`production/halts.py`); HALT area |
| REQ-STRAT-XA-5 | Backup and restore keep the registry, artifacts, status history and model versions together, and a restored strategy loads and passes REQ-STRAT-REG-3. | must | partial | Relative paths tested (`test_registry_artifact_paths.py`); backup content list not checked. OPS area |
| REQ-STRAT-XA-6 | A model swap takes effect at the next tick, never inside a running tick or an intraday engine session. | must | new | Tick reads live version per run; engine (`engine/`) behaviour on swap not read |
| REQ-STRAT-XA-7 | The assistant can read strategies, verdicts and history, and can draft a Studio rule for a person to save, but never registers, promotes, swaps or retires. | must | partial | Never-offered list (REQ-STRAT-REG-15); draft-only rule for Studio not checked. CHAT area |
| REQ-STRAT-XA-8 | Retrain uses the same lake read path and point in time members as the lab, and a retrain on missing data fails the version with the preflight message, never fits on partial data silently. | must | partial | PIT members (REQ-STRAT-MODEL-4); preflight in retrain not read. DATA and LAB areas |

## Conflicts resolved

- Rule strategies and the hypothesis warning: every Studio strategy triggers the empty-hypothesis warning (P1) because RuleSpec has no hypothesis field. Resolved by REQ-STRAT-STUDIO-23 (ask for it in the Studio) rather than weakening the warning.
- Put on trial without a lab run (REQ-STRAT-STUDIO-11) vs the go-live survival check (REQ-STRAT-GATE-3): both stay. A Studio strategy can trial on paper, but approval needs a lab run or an override. REQ-STRAT-STUDIO-13 makes that visible before the click.
- Server step-up vs scripts: the console asks for a fresh code on model swap, the server does not. Server step-up would block API-token automation of swaps and promotions. The owner chose safety (STRAT3): REQ-STRAT-GATE-13 asks for a fresh second factor on every promotion and REQ-STRAT-MODEL-15 on every swap, so API tokens cannot promote or swap.
- SR 11-7 vs SR 26-2: SR 11-7 was superseded on 2026-04-17. Requirements cite both, and follow SR 26-2's risk-based view (REQ-STRAT-INV-7): heavy review only for strategies that touch real money.
- Shared registry against strangers: REQ-STRAT-SEC-6 only warns the author that a registered strategy becomes visible to everyone. The owner chose no listing gate (S9): the author warning is enough, and REQ-STRAT-SEC-10 keeps escaping and reporting.
- Effective challenge with one admin and open sign-up: REQ-STRAT-REG-19 makes separate approval the default and allows self-approval only as a logged, reasoned exception.
- "Never stall" is principle P49 in `docs/principles.md` (PR #101); rows citing "the never-stall bar" (REQ-STRAT-CODE-6, REQ-STRAT-MODEL-17, REQ-STRAT-WRAP-5, REQ-STRAT-LIM-5) mean P49. Owner decisions of 2026-12-06 are in [decisions.md](decisions.md).
- Step-up inconsistency: enabling `auto` directly needs step-up (`auth/policy.py:80`), but a promotion that creates an `auto` subscription does not (`:88`). REQ-STRAT-SEC-3 states one rule for both; REQ-STRAT-GATE-13 and REQ-STRAT-MODEL-15 are its console and swap cases, not separate policies.
- Duplicates checked: REQ-STRAT-STUDIO-9 (register from a lab run) and REQ-STRAT-STUDIO-12 (trial vs promote) overlap on `strategy.promote`; both kept because they guard different routes. REQ-STRAT-XC-2 and REQ-STRAT-SEC-8 overlap; SEC-8 is the security view of the same rule and is tested by the same test.
- Statuses corrected in the critic pass: REQ-STRAT-MON-2 to existing (actor and reason read in `quit_rule.py`); REQ-STRAT-STUDIO-16, REQ-STRAT-UI-4 and REQ-STRAT-UI-6 to partial (doc only); REQ-STRAT-REG-13 reworded (traders can trial their own draft).

## Out of scope

- The lab's tuners, objectives, survival tests and presets themselves (LAB area). This file only covers how their reports gate promotion.
- Portfolio construction, risk rules, subscriptions and follow modes beyond what a status change triggers (PORTFOLIO and PROD areas).
- Live stage gates for portfolios (`production/live/`), broker routing and tickets (LIVE area).
- The assistant's own tool rules beyond the never-offered list (CHAT requirements).
- Factor library internals (`factors/`), except as Studio indicators.
- Legal compliance with SR 26-2, FINRA or RTS 6: Stonks is not a bank or an investment firm; these are used as practice only.
