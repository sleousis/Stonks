// AG-UI events on GET /api/assistant/conversations/{id}/events.
// Written from the spec; the Python encoder (src/stonks/api/agui.py) must match.
// Every event has seq (per conversation, strictly increasing) and timestamp (server epoch ms).

export type ThreadId = string; // conversation id, cnv_<hex>
export type RunId = string; // turn id, trn_<hex>

export type RunKind =
  'message' | 'edit' | 'regenerate' | 'retry' | 'continue' | 'keep_going' | 'resume' | 'refresh';

export type Ending =
  | 'answered'
  | 'stopped'
  | 'length'
  | 'empty_reasoning'
  | 'max_steps'
  | 'loop_detected'
  | 'repetition_stopped'
  | 'deadline'
  | 'interrupted'
  | 'awaiting_confirm'
  | 'awaiting_input'
  | 'paused_update'
  | 'refused';

export type ErrorCode =
  | 'model_offline'
  | 'model_connect_timeout'
  | 'model_first_byte_timeout'
  | 'model_idle_timeout'
  | 'model_not_found'
  | 'model_oom'
  | 'model_low_memory'
  | 'model_load_failed'
  | 'model_overloaded'
  | 'gpu_busy'
  | 'invalid_history'
  | 'turn_deadline'
  | 'context_overflow'
  | 'rate_limited'
  | 'daily_cap'
  | 'frozen'
  | 'session_revoked'
  | 'remote_model'
  | 'store_busy'
  | 'not_configured'
  | 'internal';

interface Base {
  seq: number;
  timestamp: number;
  runId?: RunId;
}

export interface RunStartedEvent extends Base {
  type: 'RUN_STARTED';
  threadId: ThreadId;
  runId: RunId;
  input: { userMessageId: number; kind: RunKind; parentRunId?: RunId };
}

export interface Interrupt {
  id: string;
  reason: 'confirm' | 'question';
  toolCallId: string;
  expiresAt: number;
  payload: ConfirmPayload | QuestionPayload;
}

export interface ConfirmPayload {
  kind: 'generic' | 'price_alert' | 'vendor_budget' | 'heavy_job';
  tool: string;
  label: string;
  verb: string; // "Create alert"
  lines: { label: string; value: string; mono?: boolean }[];
  cost?: { eodhdCalls: number; remainingToday: number | null };
  job?: { trials: number; estimatedSeconds: number | null };
}

export interface QuestionPayload {
  prompt: string;
  kind: 'choices' | 'form';
  choices?: { id: string; label: string; detail?: string }[];
  fields?: {
    id: string;
    label: string;
    type: 'number' | 'text' | 'select';
    options?: string[];
    required: boolean;
  }[];
  /** The question is which listing of this company is meant (CHAT-TOOL-21). */
  listing?: { company?: string };
}

/** What a turn used, summed by the server (RUN_FINISHED, RUN_ERROR, runningTurn). */
export interface RunUsage {
  promptTokens?: number | null;
  completionTokens?: number | null;
  tokensPerSecond?: number | null;
  loadMs?: number | null;
  elapsedMs?: number | null;
  modelCalls?: number;
  toolMs?: number;
  /** Loop steps that ran tools (CHAT-STREAM-11). */
  toolSteps?: number;
}

export interface RunFinishedEvent extends Base {
  type: 'RUN_FINISHED';
  threadId: ThreadId;
  runId: RunId;
  outcome: 'success' | 'interrupt';
  interrupts?: Interrupt[];
  result: { ending: Ending; assistantMessageId: number | null };
  usage?: RunUsage;
}

export interface RunErrorEvent extends Base {
  type: 'RUN_ERROR';
  message: string; // plain sentence, safe for everyone
  code: ErrorCode;
  retryAfterMs?: number;
  partialKept: boolean;
  usage?: RunUsage;
}

export interface StepEvent extends Base {
  type: 'STEP_STARTED' | 'STEP_FINISHED';
  stepName: string; // "skill:portfolio-review:2" or "tool:3"
}

export interface TextMessageStartEvent extends Base {
  type: 'TEXT_MESSAGE_START';
  messageId: number;
  role: 'assistant';
}
export interface TextMessageContentEvent extends Base {
  type: 'TEXT_MESSAGE_CONTENT';
  messageId: number;
  delta: string;
}
export interface TextMessageEndEvent extends Base {
  type: 'TEXT_MESSAGE_END';
  messageId: number;
}

export interface ReasoningEvent extends Base {
  type: 'REASONING_START' | 'REASONING_MESSAGE_START' | 'REASONING_MESSAGE_END' | 'REASONING_END';
  messageId: number;
  /** Which reasoning segment of the message, from 0: one per model call that reasons. */
  segment?: number;
  /** On the END events: how long the segment ran. */
  durationMs?: number;
  /** On the END events, when the model reported it. */
  tokens?: number;
}

/** One stored reasoning segment (message meta ``reasoningSegments``). */
export interface ReasoningSegment {
  segment: number;
  text: string;
  durationMs: number;
  /** The index of the message part it follows (-1: before every part). */
  afterPartIndex: number;
}
export interface ReasoningContentEvent extends Base {
  type: 'REASONING_MESSAGE_CONTENT';
  messageId: number;
  delta: string;
}

export interface ToolCallStartEvent extends Base {
  type: 'TOOL_CALL_START';
  toolCallId: string;
  toolCallName: string;
  parentMessageId: number;
}
export interface ToolCallArgsEvent extends Base {
  type: 'TOOL_CALL_ARGS';
  toolCallId: string;
  delta: string;
}
export interface ToolCallEndEvent extends Base {
  type: 'TOOL_CALL_END';
  toolCallId: string;
}
export interface ToolCallResultEvent extends Base {
  type: 'TOOL_CALL_RESULT';
  messageId: number;
  toolCallId: string;
  content: string; // the shortened JSON the model saw
  role: 'tool';
}

// ---- Stonks custom events ----------------------------------------------------

export type StatusPhase =
  | 'queued'
  | 'loading_model'
  | 'thinking'
  | 'tool'
  | 'writing'
  | 'checking_figures'
  | 'idle_wait'
  | 'stopping'
  | 'finishing_write';

export interface StatusValue {
  phase: StatusPhase;
  startedAt: number;
  ahead?: number; // queued
  step?: number; // tool
  maxSteps?: number;
  toolLabel?: string;
  /** A plain sentence for the spinner ("Pulling prices for AAPL.US"). */
  label?: string;
  /** loading_model: the model being loaded. */
  model?: string;
  sinceMs?: number; // idle_wait
  contextPct?: number;
  switch?: StatusSwitch; // loading_model: the model slot's switch, phase by phase
}

/** The part of a model switch the status line reads (snake case, as the slot sends it). */
export interface StatusSwitch {
  status?: string; // waiting | unloading | loading | warming | ready | failed ...
  estimate_seconds?: number | null;
  slow?: boolean;
  first_loads?: boolean;
  to_label?: string;
}

export type ToolStatus =
  'running' | 'waiting' | 'done' | 'failed' | 'timed_out' | 'cancelled' | 'not_run';

export interface ToolMeta {
  toolCallId: string;
  tool: string;
  label: string;
  badge: 'reads' | 'changes';
  status: ToolStatus;
  reason?: string; // plain guard or failure reason
  durationMs?: number;
  trimmed?: { shownChars: number; totalChars: number };
  external?: boolean;
  change?: { summary: string; link?: string; undo?: boolean; undone?: boolean };
  jobId?: string;
  /** running: server epoch ms the tool started. */
  startedAt?: number;
  /** Plain text, at most 80 characters ("AAPL.US, MSFT.US · 1y daily"). */
  argsSummary?: string;
  /** Terminal: plain text, at most 80 characters ("252 rows"). */
  resultSummary?: string;
  /** running: this call's place among the calls of the step, from 1. */
  index?: number;
  total?: number;
}

/** Live token use during a model call, at most once a second. */
export interface UsageValue {
  runId: RunId;
  completionTokens: number;
  tokensPerSecond: number | null;
  elapsedMs: number;
  /** True while counted from characters; false once the model reports. */
  estimated: boolean;
  contextPct?: number;
}

export interface ToolProgressValue {
  toolCallId: string;
  message?: string;
  pct?: number;
  jobId?: string;
}

export type PlanItemStatus = 'pending' | 'active' | 'done' | 'skipped';

export interface PlanValue {
  runId: RunId;
  items: { id: string; text: string; status: PlanItemStatus }[];
}

/** The app restarts for an update: the turn stopped between steps and goes on after it. */
export interface PausedValue {
  runId: RunId;
  resumeAfter: 'update';
  /** English fallback for a client without its own words. */
  text: string;
}

export interface StopAckValue {
  runId: RunId;
  /** A change was running: it finishes before the turn stops. */
  writeRunning: boolean;
}

/** What the assistant may do in a chat. */
export type ChatMode = 'ask' | 'auto' | 'research';

export type WidgetKind =
  'price_chart' | 'positions' | 'pnl' | 'run_card' | 'flow_suggestion' | 'table' | 'empty';

export interface Widget {
  toolCallId: string;
  kind: WidgetKind | string; // unknown kinds fall back to fallbackMarkdown
  version: 1;
  mode?: 'PAPER' | 'LIVE';
  data: unknown; // per-kind shape documented in docs/design/assistant-chat.md
  totalRows?: number;
  shownRows?: number;
  caption?: {
    adjusted?: boolean;
    asOf?: number;
    interval?: string;
    label?: 'model_forecast' | 'backtest';
  };
  /** `portfolio`: the book the page should show, selected before it opens (CHAT-GENUI-6). */
  openInStonks?: { path: string; query?: Record<string, string>; portfolio?: string };
  fallbackMarkdown: string;
}

export type SuggestedOrderStatus =
  | 'pending'
  | 'needs_recheck'
  | 'approved'
  | 'rejected'
  | 'expired'
  | 'withdrawn'
  | 'voided'
  | 'submitted'
  | 'working'
  | 'filled'
  | 'cancelled';

export interface SuggestedOrder {
  draftId: string;
  toolCallId: string;
  stamp: 'PAPER' | 'LIVE';
  side: 'buy' | 'sell';
  quantity: number;
  ticker: string;
  instrumentName: string | null;
  orderType: 'limit' | 'market';
  limit: number | null;
  lastClose: number;
  distancePct: number | null;
  quoteAsOf: number;
  notional: number;
  instrumentCurrency: string;
  baseCurrency: string;
  convertedNotional: number | null;
  fxRateDate: string | null;
  capCurrency: string;
  maxOrderNotional: number;
  remainingDayNotional: number;
  portfolioId: string;
  portfolioName: string;
  expiresAt: number;
  firstExecution: { exchangeTime: string; localTime: string; extendedHours: boolean } | null;
  risk: {
    passed: boolean;
    checks: { name: string; ok: boolean; reason?: string }[];
    /** Approving asks for this amount to be typed (REQ-PORT-PRE-14). */
    largeOrder?: { notional: number; currency: string } | null;
  };
  haltStatus: 'none' | 'halted' | 'unknown';
  sessionWarning: 'opening_auction' | 'close' | null;
  waitingForTradingRun: boolean;
  submitWindowOpensAt: number | null;
  status: SuggestedOrderStatus;
  voidReason?: 'split' | 'ex_dividend' | 'ticker_change';
  replacedByVersion?: number;
  /** Checked again into this draft (CHAT-GENUI-10): the card offers no action. */
  replacedBy?: string;
  sources: string[]; // toolCallIds
}

export interface OrderStatusValue {
  draftId: string;
  status: SuggestedOrderStatus;
  at: number;
  reason?: string;
  replacedByVersion?: number;
  replacedBy?: string;
}

export type FigureStatus =
  | 'pending'
  | 'verified'
  | 'unverified'
  | 'not_from_stonks'
  | 'data_quality'
  | 'mixed_modes'
  | 'mixed_currency'
  | 'memory';

/** Where a figure came from: a tool card, or a file the person attached (CHAT-GRND-1). */
export interface FigureSource {
  toolCallId: string | null; // null: it came from a file
  tool: string;
  key: string;
  asOf: number | null;
  /** The attached file's name. */
  file?: string;
  ticker?: string;
  /** What its row is called when that is no ticker: "Technology", "250 call". */
  row?: string;
  /** The name of the value in the result, as the tool wrote it. */
  field?: string;
  measure?: { id: string; label: string };
  /** The day of the row (YYYY-MM-DD). */
  day?: string;
  value?: number;
  unit?: 'money' | 'percent' | 'ratio' | 'count';
  currency?: string;
}

/** What the answer says about a figure that its data does not (CHAT-GRND-2). */
export interface FigureMismatch {
  on: 'ticker' | 'measure' | 'unit' | 'sign' | 'date' | 'row';
  said?: string;
}

export interface Figure {
  text: string;
  occurrence: number; // n-th occurrence of text in the answer's plain text, from 0
  status: FigureStatus;
  source?: FigureSource;
  /** Set on an unverified figure the data holds as something else. */
  mismatch?: FigureMismatch;
  computable?: {
    kind: 'return' | 'pnl' | 'position_value' | 'position_size';
    args: Record<string, string>;
  };
  reason?: string;
  /** Where the data-quality reason is shown (CHAT-GRND-17). */
  link?: string;
}

/** A backtest or lab window against the model's training cutoff (CHAT-GRND-19). */
export interface CutoffNote {
  tool: string;
  start: string;
  end: string | null;
  cutoff: string;
  after: boolean;
}

export interface Grounding {
  messageId: number;
  state: 'checked' | 'timed_out';
  figures: Figure[];
  claims: { text: string; occurrence: number; kind: 'action' | 'order' }[];
  memoryClaims: { text: string; occurrence: number }[];
  asOf: { oldest: number; newest: number } | null;
  stale: { kind: 'prices' | 'broker_sync'; day?: string; sessions?: number; at?: number } | null;
  notChecked: { what: string; reason: string }[];
  mostlyUnverified: boolean;
  /** The past day the question asked about (YYYY-MM-DD, CHAT-GRND-9). */
  asKnownOn?: string;
  /** Backtest windows against the model's training cutoff (CHAT-GRND-19). */
  cutoff?: CutoffNote[];
  /** The oldest broker sync the answer rests on (CHAT-GRND-20). */
  brokerSync?: { at: number; failed: boolean; stale: boolean } | null;
}

export type NoticeKind =
  | 'disclaimer'
  | 'portfolio_changed'
  | 'skill_deleted'
  | 'model_fallback'
  | 'across_users'
  | 'standing_changes'
  | 'tools_trimmed'
  | 'after_cutoff'
  | 'context_dropped'
  | 'summarized'
  | 'context_truncated'
  | 'memory_saved'
  | 'order_claim'
  | 'job_finished';

export interface Notice {
  kind: NoticeKind;
  messageId?: number;
  data: Record<string, string | number | boolean | null>;
}

export interface Outcome {
  runId: RunId;
  changes: {
    summary: string;
    toolCallId: string;
    link?: string;
    undo: boolean;
    undone?: boolean;
  }[];
  suggestedOrders: number;
  ordersPlaced: 0;
}

/** A follow-up chip under an answer (CHAT-CONV-17): a tap fills the composer, never sends. */
export interface FollowUp {
  kind: 'check' | 'topic';
  /** The English catalogue text; the console shows it in the desk's language. */
  text: string;
}

export interface FollowUpsValue {
  messageId: number;
  items: FollowUp[];
}

export type QueueItemState = 'queued' | 'held' | 'waiting_other_chat' | 'waiting_edit' | 'starting';

export interface QueueItem {
  id: string;
  clientMessageId: string;
  text: string;
  attachmentIds: string[];
  contextRefs: { kind: string; id: string; label: string }[];
  state: QueueItemState;
  otherConversation?: { id: string; title: string };
  createdAt: number;
}

export interface QueueSnapshot {
  conversationId: ThreadId;
  items: QueueItem[];
  hold: null | 'card' | 'question' | 'stopped' | 'error' | 'suggested_order';
}

export interface ConversationChange {
  title?: string;
  deleted?: boolean;
  restored?: boolean;
  skill?: { id: string; name: string; deleted: boolean } | null;
  portfolio?: { id: string; name: string; stamp: 'PAPER' | 'LIVE'; gone: boolean } | null;
  thinking?: boolean;
  /** The chat's picked model (catalog id); null: the default (CHAT-MODEL-9). */
  model?: string | null;
  askBeforeChange?: boolean;
  mode?: ChatMode;
  activeLeafId?: number;
}

export interface UserMessageEcho {
  messageId: number;
  clientMessageId: string;
  parentId: number | null;
  text: string;
  attachmentIds: string[];
  createdAt: number;
}

export type CustomEvent =
  | (Base & { type: 'CUSTOM'; name: 'stonks.status'; value: StatusValue })
  | (Base & { type: 'CUSTOM'; name: 'stonks.tool_meta'; value: ToolMeta })
  | (Base & { type: 'CUSTOM'; name: 'stonks.widget'; value: Widget })
  | (Base & { type: 'CUSTOM'; name: 'stonks.suggested_order'; value: SuggestedOrder })
  | (Base & { type: 'CUSTOM'; name: 'stonks.order_status'; value: OrderStatusValue })
  | (Base & { type: 'CUSTOM'; name: 'stonks.grounding'; value: Grounding })
  | (Base & { type: 'CUSTOM'; name: 'stonks.notice'; value: Notice })
  | (Base & { type: 'CUSTOM'; name: 'stonks.outcome'; value: Outcome })
  | (Base & { type: 'CUSTOM'; name: 'stonks.follow_ups'; value: FollowUpsValue })
  | (Base & { type: 'CUSTOM'; name: 'stonks.queue'; value: QueueSnapshot })
  | (Base & { type: 'CUSTOM'; name: 'stonks.conversation'; value: ConversationChange })
  | (Base & { type: 'CUSTOM'; name: 'stonks.user_message'; value: UserMessageEcho })
  | (Base & {
      type: 'CUSTOM';
      name: 'stonks.reset';
      value: { reason: 'buffer_expired' | 'deleted' };
    })
  | (Base & { type: 'CUSTOM'; name: 'stonks.heartbeat'; value: { serverTime: number } })
  | (Base & { type: 'CUSTOM'; name: 'stonks.usage'; value: UsageValue })
  | (Base & { type: 'CUSTOM'; name: 'stonks.tool_progress'; value: ToolProgressValue })
  | (Base & { type: 'CUSTOM'; name: 'stonks.plan'; value: PlanValue })
  | (Base & { type: 'CUSTOM'; name: 'stonks.stop_ack'; value: StopAckValue })
  | (Base & { type: 'CUSTOM'; name: 'stonks.paused'; value: PausedValue });

export type AssistantStreamEvent =
  | RunStartedEvent
  | RunFinishedEvent
  | RunErrorEvent
  | StepEvent
  | TextMessageStartEvent
  | TextMessageContentEvent
  | TextMessageEndEvent
  | ReasoningEvent
  | ReasoningContentEvent
  | ToolCallStartEvent
  | ToolCallArgsEvent
  | ToolCallEndEvent
  | ToolCallResultEvent
  | CustomEvent;
