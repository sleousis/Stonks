// The live layer's event fields (spec "Assistant chat: live layer", section 3).
//
// The backend lane adds these to api/assistant-events.ts. Until that lands the
// transcript reads them through these shapes, every field optional, so a
// server that does not send them yet still works: an unknown phase falls back
// to "Thinking", a missing segment counts in arrival order, and no usage simply
// hides the token count.

/** Phases a newer server may send next to StatusPhase. */
export type LivePhase =
  | 'queued'
  | 'loading_model'
  | 'thinking'
  | 'tool'
  | 'writing'
  | 'checking_figures'
  | 'idle_wait'
  | 'stopping'
  | 'finishing_write';

/** stonks.status extras: a plain sentence for the line while a tool runs. */
export interface LiveStatusExtras {
  label?: string;
  model?: string;
}

/** REASONING_* extras: which model call reasoned, and for how long. */
export interface LiveReasoningExtras {
  segment?: number;
  durationMs?: number;
  tokens?: number;
}

/** stonks.tool_meta extras. */
export interface LiveToolExtras {
  /** Epoch ms on the server clock. */
  startedAt?: number;
  /** At most 80 characters, for example "AAPL.US, MSFT.US · 1y daily". */
  argsSummary?: string;
  /** At most 80 characters, for example "252 rows". */
  resultSummary?: string;
  index?: number;
  total?: number;
}

/** RUN_FINISHED / RUN_ERROR extras and the stored turn's usage. */
export interface RunUsage {
  promptTokens?: number;
  completionTokens?: number;
  tokensPerSecond?: number;
  loadMs?: number;
  elapsedMs?: number;
  modelCalls?: number;
  toolMs?: number;
  /** Loop steps that ran tools (CHAT-STREAM-11). */
  toolSteps?: number;
}

/** CUSTOM stonks.usage: at most once a second during a model call. */
export interface LiveUsage {
  runId?: string;
  completionTokens: number;
  tokensPerSecond?: number;
  elapsedMs?: number;
  estimated: boolean;
  contextPct?: number;
}

/** CUSTOM stonks.tool_progress. */
export interface ToolProgress {
  toolCallId: string;
  message?: string;
  pct?: number;
  jobId?: string;
}

export type PlanItemStatus = 'pending' | 'active' | 'done' | 'skipped';

export interface PlanItem {
  id: string;
  text: string;
  status: PlanItemStatus;
}

/** CUSTOM stonks.plan: a full snapshot each time. */
export interface Plan {
  runId: string;
  items: PlanItem[];
}

/** CUSTOM stonks.stop_ack: sent before the server cancels the turn. */
export interface StopAck {
  runId: string;
  writeRunning: boolean;
}

/** GET conversation runningTurn extras. */
export interface LiveRunningTurn {
  id: string;
  startedAt: string;
  kind: string;
  startSeq?: number;
  status?: { phase: string; startedAt: number } & Record<string, unknown>;
  usage?: LiveUsage | null;
}

/** One stored thinking segment of a finished answer (message meta). */
export interface StoredReasoningSegment {
  segment: number;
  text: string;
  durationMs: number;
  afterPartIndex: number;
}

/** The custom event names the live layer reads. */
export type LiveCustomName =
  'stonks.usage' | 'stonks.tool_progress' | 'stonks.plan' | 'stonks.stop_ack';
