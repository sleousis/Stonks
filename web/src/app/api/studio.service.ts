import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  acceptFlowProposal,
  compareDraftVersions,
  createDraft,
  createDraftFromStrategy,
  deleteDraft,
  disableDraft,
  duplicateDraft,
  editDraftFlow,
  enableDraft,
  estimateDraftTest,
  exportDraft,
  fetchFlowValueNames,
  getBlockCatalogue,
  getDraft,
  getDraftChecks,
  getDraftFlow,
  getFlowProposal,
  getFlowValues,
  getDraftJobs,
  getDraftLockbox,
  getDraftTradingView,
  getDraftTrialCheck,
  getStrategyFlow,
  getStrategyTradingView,
  getStudioCapabilities,
  getRuleSpecSchema,
  importDraft,
  listDraftBacktests,
  listDraftRevisions,
  listDraftUpgrades,
  listDrafts,
  listFlowProposals,
  listStudioTemplates,
  moveDraftPracticeEnd,
  openDraftLockbox,
  openStudioFirstVisit,
  previewDraftExport,
  previewStrategyCopy,
  quickTestDraft,
  registerDraft,
  rejectFlowProposal,
  restoreDraftRevision,
  sendDraftCopy,
  startDraftBacktest,
  startDraftLabRun,
  stopDraftCopies,
  takeStrategyCopy,
  updateDraft,
  validateDraft,
  validateRuleSpec,
} from './generated/sdk/studio.gen';
import type {
  BlockCatalogue,
  DraftBacktestRequest,
  DraftCreate,
  DraftLabRunRequest,
  DraftUpdate,
  FlowEditRequest,
  FlowValuesRequest,
  LockboxRequest,
  QuickTestRequest,
  FetchNamesRequest,
  ListDraftBacktestsData,
  ListDraftRevisionsData,
  ListDraftsData,
  RegisterDraftRequest,
  SpecValidateRequest,
  StatusChangeRequest,
  ValidateRequest,
} from './models';

/** Strategy Studio: rule-spec drafts, validation, draft backtests/lab runs, register. */
@Injectable({ providedIn: 'root' })
export class StudioService {
  /** What this server allows (e.g. code strategies). */
  capabilities() {
    return unwrap(getStudioCapabilities());
  }

  drafts(query?: ListDraftsData['query']) {
    return unwrap(listDrafts({ query }));
  }

  draft(draftId: string) {
    return unwrap(getDraft({ path: { draft_id: draftId } }));
  }

  create(body: DraftCreate) {
    return unwrap(createDraft({ body }));
  }

  /** `silent` skips the error toast (edits save on their own: the page says it failed). */
  update(draftId: string, body: DraftUpdate, silent = false) {
    return unwrap(
      updateDraft({
        path: { draft_id: draftId },
        body,
        headers: silent ? SILENT_HEADERS : undefined,
      }),
    );
  }

  /** A copy of one of your drafts, named "Copy of ...". */
  duplicate(draftId: string) {
    return unwrap(duplicateDraft({ path: { draft_id: draftId } }));
  }

  /** A new draft from a registered rule strategy's rules. */
  fromStrategy(strategyId: string) {
    return unwrap(createDraftFromStrategy({ path: { strategy_id: strategyId } }));
  }

  /** The draft's saved revisions, newest first. */
  revisions(draftId: string, query?: ListDraftRevisionsData['query']) {
    return unwrap(listDraftRevisions({ path: { draft_id: draftId }, query }));
  }

  /** Put an earlier revision back; the restore is a new revision. */
  restoreRevision(draftId: string, revision: number) {
    return unwrap(restoreDraftRevision({ path: { draft_id: draftId, number: revision } }));
  }

  /** How many of its names the daily trading run does not trade. */
  trialCheck(draftId: string) {
    return unwrap(getDraftTrialCheck({ path: { draft_id: draftId }, headers: SILENT_HEADERS }));
  }

  /** The saved draft as a TradingView script. The panel shows a failure itself. */
  draftTradingView(draftId: string) {
    return unwrap(getDraftTradingView({ path: { draft_id: draftId }, headers: SILENT_HEADERS }));
  }

  /** A registered rule strategy as a TradingView script. */
  strategyTradingView(strategyId: string) {
    return unwrap(
      getStrategyTradingView({ path: { strategy_id: strategyId }, headers: SILENT_HEADERS }),
    );
  }

  delete(draftId: string) {
    return unwrap(deleteDraft({ path: { draft_id: draftId } }));
  }

  /** How often the strategy was checked and where its practice window ends (quiet on failure). */
  checks(draftId: string) {
    return unwrap(getDraftChecks({ path: { draft_id: draftId }, headers: SILENT_HEADERS }));
  }

  movePracticeEnd(draftId: string, practiceEnd: string) {
    return unwrap(
      moveDraftPracticeEnd({ path: { draft_id: draftId }, body: { practice_end: practiceEnd } }),
    );
  }

  validate(draftId: string, body?: ValidateRequest | null) {
    return unwrap(validateDraft({ path: { draft_id: draftId }, body }));
  }

  /** `silent` skips the error toast (the builder validates in the background as you type). */
  validateSpec(body: SpecValidateRequest, silent = false) {
    return unwrap(validateRuleSpec({ body, headers: silent ? SILENT_HEADERS : undefined }));
  }

  /** The draft's newest backtest and lab run with their requests, in any state. */
  jobs(draftId: string) {
    return unwrap(getDraftJobs({ path: { draft_id: draftId }, headers: SILENT_HEADERS }));
  }

  startBacktest(draftId: string, body: DraftBacktestRequest) {
    return unwrap(startDraftBacktest({ path: { draft_id: draftId }, body }));
  }

  /** The draft's finished backtests, newest first, and how often it was tried (P2). */
  backtests(draftId: string, query?: ListDraftBacktestsData['query']) {
    return unwrap(listDraftBacktests({ path: { draft_id: draftId }, query }));
  }

  /** `silent` skips the error toast: the caller shows a lockbox refusal by the window. */
  startLabRun(draftId: string, body: DraftLabRunRequest, silent = false) {
    return unwrap(
      startDraftLabRun({
        path: { draft_id: draftId },
        body,
        headers: silent ? SILENT_HEADERS : undefined,
      }),
    );
  }

  /** `open_lists`: your private lists you said yes to opening with it (REQ-FLOW-SAFE-4). */
  register(draftId: string, body?: RegisterDraftRequest) {
    return unwrap(registerDraft({ path: { draft_id: draftId }, body }));
  }

  /** Two versions side by side: what changed, and their results (REQ-FLOW-VER-3). */
  compareVersions(draftId: string, first: number, second: number) {
    return unwrap(compareDraftVersions({ path: { draft_id: draftId }, query: { first, second } }));
  }

  /** What newer versions of its blocks would do differently (REQ-FLOW-VER-4). */
  upgrades(draftId: string) {
    return unwrap(listDraftUpgrades({ path: { draft_id: draftId } }));
  }

  /** What goes along in a file, asked before it is made (REQ-FLOW-SHARE-3). */
  exportPreview(draftId: string) {
    return unwrap(previewDraftExport({ path: { draft_id: draftId } }));
  }

  export(draftId: string, notes: boolean) {
    return unwrap(exportDraft({ path: { draft_id: draftId }, body: { notes } }));
  }

  /** A strategy file as a new draft of yours (REQ-FLOW-SHARE-1). */
  import(file: Record<string, unknown>) {
    return unwrap(importDraft({ body: { file } }));
  }

  /** A link another member opens once for a copy of their own (REQ-FLOW-SHARE-2). */
  sendCopy(draftId: string, notes: boolean) {
    return unwrap(sendDraftCopy({ path: { draft_id: draftId }, body: { notes } }));
  }

  /** Closes every link of the draft that nobody used yet. */
  stopCopies(draftId: string) {
    return unwrap(stopDraftCopies({ path: { draft_id: draftId } }));
  }

  /** What a copy another member sent holds. The page shows a failure itself. */
  copyPreview(token: string) {
    return unwrap(previewStrategyCopy({ path: { token }, headers: SILENT_HEADERS }));
  }

  takeCopy(token: string) {
    return unwrap(takeStrategyCopy({ path: { token } }));
  }

  /** A change the assistant suggested, before and after (REQ-FLOW-AI-1). */
  suggestion(id: string) {
    return unwrap(getFlowProposal({ path: { proposal_id: id }, headers: SILENT_HEADERS }));
  }

  /** The suggestions for a draft that wait for an answer (quiet on failure). */
  async suggestions(draftId: string) {
    const query = { draft_id: draftId };
    return (await unwrap(listFlowProposals({ query, headers: SILENT_HEADERS }))).items;
  }

  acceptSuggestion(id: string) {
    return unwrap(acceptFlowProposal({ path: { proposal_id: id }, headers: SILENT_HEADERS }));
  }

  rejectSuggestion(id: string) {
    return unwrap(rejectFlowProposal({ path: { proposal_id: id } }));
  }

  /** The final check of a strategy and what it waits for (REQ-FLOW-HONEST-8). */
  lockbox(draftId: string) {
    return unwrap(getDraftLockbox({ path: { draft_id: draftId }, headers: SILENT_HEADERS }));
  }

  openLockbox(draftId: string, body: LockboxRequest) {
    return unwrap(openDraftLockbox({ path: { draft_id: draftId }, body }));
  }

  /** Promote the registered strategy: the same go-live gate (409) as Strategies. */
  enable(draftId: string, body: StatusChangeRequest, silent = false) {
    return unwrap(
      enableDraft({
        path: { draft_id: draftId },
        body,
        headers: silent ? SILENT_HEADERS : undefined,
      }),
    );
  }

  /** Back to shadow; `reason` is required. */
  disable(draftId: string, body: StatusChangeRequest) {
    return unwrap(disableDraft({ path: { draft_id: draftId }, body }));
  }

  schema() {
    return unwrap(getRuleSpecSchema());
  }

  templates() {
    return unwrap(listStudioTemplates());
  }

  /** The draft a person's first visit opens, or none on a later visit. Silent: the list opens either way. */
  firstVisit() {
    return unwrap(openStudioFirstVisit({ headers: SILENT_HEADERS }));
  }

  /** Every block, or those of the Add list that match `q` in English or Greek. */
  catalogue(q = ''): Promise<BlockCatalogue> {
    if (q) return unwrap(getBlockCatalogue({ query: { q } }));
    // Read once: the editor and the names in a comparison share it. A failed
    // read is asked again.
    this.blocks ??= unwrap(getBlockCatalogue({})).catch((e: unknown) => {
      this.blocks = null;
      throw e;
    });
    return this.blocks;
  }

  private blocks: Promise<BlockCatalogue> | null = null;

  /** A rule draft as blocks, with its check and the revision to edit. */
  flow(draftId: string) {
    return unwrap(getDraftFlow({ path: { draft_id: draftId } }));
  }

  /** The rules a registered strategy runs, as blocks to read (REQ-FLOW-MIG-3). */
  strategyFlow(strategyId: string) {
    return unwrap(getStrategyFlow({ path: { strategy_id: strategyId } }));
  }

  /**
   * Typed edits on a named revision, all or none. Silent: the editor says
   * what went wrong beside the block, in place of a toast.
   */
  editFlow(draftId: string, body: FlowEditRequest) {
    return unwrap(editDraftFlow({ path: { draft_id: draftId }, body, headers: SILENT_HEADERS }));
  }

  /**
   * What every block says for one stock up to one day (REQ-FLOW-LIVE-1).
   * Silent: the values strip says what went wrong, and an edit never waits on it.
   */
  values(draftId: string, body: FlowValuesRequest) {
    return unwrap(getFlowValues({ path: { draft_id: draftId }, body, headers: SILENT_HEADERS }));
  }

  /** Fetch the bars the block values lack, as the lab's data job (REQ-FLOW-LIVE-8). */
  fetchNames(draftId: string, body: FetchNamesRequest) {
    return unwrap(fetchFlowValueNames({ path: { draft_id: draftId }, body }));
  }

  /**
   * A quick test (REQ-FLOW-TEST-1): the real backtest over up to 20 names
   * Stonks picks from the lineage and 5 years up to the practice end.
   */
  quickTest(draftId: string, body: QuickTestRequest = {}) {
    return unwrap(quickTestDraft({ path: { draft_id: draftId }, body }));
  }

  /** What a backtest with this body would cost before it starts (REQ-FLOW-LIMIT-2). */
  estimateTest(draftId: string, body: DraftBacktestRequest) {
    return unwrap(
      estimateDraftTest({ path: { draft_id: draftId }, body, headers: SILENT_HEADERS }),
    );
  }
}
