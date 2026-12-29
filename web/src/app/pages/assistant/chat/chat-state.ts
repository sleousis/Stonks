import type {
  AssistantStreamEvent,
  ConversationChange,
  Ending,
  ErrorCode,
  FollowUp,
  Grounding,
  Interrupt,
  Notice,
  Outcome,
  QueueItem,
  QueueSnapshot,
  StatusValue,
  SuggestedOrder,
  ToolMeta,
  Widget,
} from '../../../api/assistant-events';
import type {
  LivePhase,
  LiveReasoningExtras,
  LiveRunningTurn,
  LiveStatusExtras,
  LiveToolExtras,
  LiveUsage,
  Plan,
  RunUsage,
  StopAck,
  StoredReasoningSegment,
  ToolProgress,
} from './live-events';
import type { AttachmentRef, ChipKind } from '../contracts';

/** One tool call of an answer, built from TOOL_CALL_* and stonks.tool_meta. */
export interface ToolRow {
  id: string;
  name: string;
  args: string;
  result: string | null;
  meta: ToolMeta | null;
  startedAt: number;
  endedAt: number | null;
  widgets: Widget[];
  orderIds: string[];
  /** The latest stonks.tool_progress of a running job-backed tool. */
  progress?: { message?: string; pct?: number } | null;
}

/** One model call's reasoning, in arrival order among the answer's parts (spec 4.4). */
export interface ThinkingPart {
  kind: 'thinking';
  segment: number;
  text: string;
  startedAt: number;
  endedAt: number | null;
  durationMs: number | null;
  /** The turn stopped while this segment streamed (C-THINK-3). */
  stopped?: boolean;
}

export type AnswerPart =
  | { kind: 'text'; messageId: number; text: string; streaming: boolean }
  | { kind: 'tools'; ids: string[] }
  | ThinkingPart;

/** What the ending summary line reads (C-LIVE-2), from RUN_FINISHED usage. */
export interface TurnSummary {
  elapsedMs: number;
  steps: number | null;
  /** Loop steps that ran tools, when the server said (CHAT-STREAM-11). */
  toolSteps?: number;
  completionTokens: number | null;
  tokensPerSecond: number | null;
  changes: number;
}

/** The status with the live layer's phases and label (spec 2, 3.3). */
export type LiveStatus = Omit<StatusValue, 'phase'> & { phase: LivePhase } & LiveStatusExtras;

/** The tool meta with the live layer's optional extras. */
export type LiveToolMeta = ToolMeta & LiveToolExtras;

export type LocalSendState = 'sending' | 'failed' | 'held_uploads' | 'held_offline' | 'held_model';

export interface ContextRefChip {
  kind: string;
  id: string;
  label: string;
  /** The thing was deleted or archived since: the chip reads "No longer exists" (CHAT-LIST-11). */
  gone?: boolean;
}

export interface AnswerInfo {
  model?: string;
  /** The model that answered, as the picker names it (CHAT-MODEL-10). */
  modelLabel?: string;
  /** The answer ran with Thinking on. */
  thinking?: boolean;
  skill?: string;
  skillVersion?: number;
  instructionsVersion?: number;
  attachments?: string[];
  /** The saved memories the turn read (CHAT-SAFE-30, CHAT-MEM-12). */
  memories?: string[];
  tools?: string[];
  tokensPerSecond?: number;
  firstTokenMs?: number;
  totalTokens?: number;
}

export interface ChatMessage {
  /** Stable render key: `c:<clientMessageId>` for your messages, `r:<runId>` or `m:<id>` for answers. */
  key: string;
  id: number | null;
  role: 'user' | 'assistant';
  createdAt: number;
  parentId: number | null;
  /** User text (the plain message). Answers keep their text in `parts`. */
  text: string;
  clientMessageId: string | null;
  attachmentIds: string[];
  /** Kind, name and size of each attachment, when the server sent them (CHAT-ATT-12). */
  attachmentRefs: AttachmentRef[];
  contextRefs: ContextRefChip[];
  local: LocalSendState | null;
  /** The model a held message waits for (CHAT-MODEL-8). */
  heldFor?: string;
  runId: string | null;
  streaming: boolean;
  parts: AnswerPart[];
  ending: Ending | null;
  error: { code: ErrorCode; message: string; retryAfterMs?: number; partialKept: boolean } | null;
  textEndedAt: number | null;
  grounding: Grounding | null;
  outcome: Outcome | null;
  notices: Notice[];
  feedback: 'up' | 'down' | null;
  info: AnswerInfo | null;
  /** Every stored row id of this answer (a turn's tool step and text rows merge into one). */
  rowIds: number[];
  /** The ending summary of a turn watched live (C-LIVE-2). */
  summary: TurnSummary | null;
  /** Follow-up chips under a finished answer (CHAT-CONV-17). */
  followUps?: FollowUp[];
}

export interface VersionInfo {
  messageId: number;
  index: number;
  count: number;
  siblingIds: number[];
  changedData: boolean[];
}

export interface RunState {
  runId: string;
  kind: string;
  startedAt: number;
  userMessageId: number;
  answerKey: string;
  /** The run paused for an update that this one goes on from. */
  continues?: string;
  /** Loop steps seen so far (STEP_STARTED). */
  steps?: number;
}

export interface ChatState {
  conversationId: string | null;
  lastSeq: number;
  /** serverTime - Date.now(), from heartbeats (CHAT-FAIL-23). */
  offsetMs: number;
  /** The active path, oldest first. */
  messages: ChatMessage[];
  tools: Record<string, ToolRow>;
  orders: Record<string, SuggestedOrder>;
  run: RunState | null;
  status: LiveStatus | null;
  queue: QueueSnapshot;
  interrupts: Interrupt[];
  versions: Record<number, VersionInfo>;
  conversation: ConversationChange;
  notices: Notice[];
  reset: null | 'buffer_expired' | 'deleted';
  /** True once a run finished whose kind needs a fresh detail (edit, regenerate, version switch). */
  needsRefetch: boolean;
  /** Token count of the running model call (stonks.usage). */
  usage: LiveUsage | null;
  /** The plan of the running or last turn (stonks.plan). */
  plan: Plan | null;
  /** The run this page watched live: its tool groups stay open until the next turn (F6). */
  watchedRunId: string | null;
  /** The server took the stop (stonks.stop_ack). */
  stopAck: StopAck | null;
}

export function emptyQueue(conversationId: string | null): QueueSnapshot {
  return { conversationId: conversationId ?? '', items: [], hold: null };
}

export function initialState(conversationId: string | null): ChatState {
  return {
    conversationId,
    lastSeq: 0,
    offsetMs: 0,
    messages: [],
    tools: {},
    orders: {},
    run: null,
    status: null,
    queue: emptyQueue(conversationId),
    interrupts: [],
    versions: {},
    conversation: {},
    notices: [],
    reset: null,
    needsRefetch: false,
    usage: null,
    plan: null,
    watchedRunId: null,
    stopAck: null,
  };
}

export function newMessage(
  partial: Partial<ChatMessage> & Pick<ChatMessage, 'key' | 'role'>,
): ChatMessage {
  return {
    id: null,
    createdAt: 0,
    parentId: null,
    text: '',
    clientMessageId: null,
    attachmentIds: [],
    attachmentRefs: [],
    contextRefs: [],
    local: null,
    runId: null,
    streaming: false,
    parts: [],
    ending: null,
    error: null,
    textEndedAt: null,
    grounding: null,
    outcome: null,
    notices: [],
    feedback: null,
    info: null,
    rowIds: [],
    summary: null,
    ...partial,
  };
}

/**
 * The version arrows of a message (CHAT-MSG-5, CHAT-QUEUE-6). The server
 * lists siblings by a turn's first row; an answer merged from several rows
 * keeps the last row's id, so every row id is tried.
 */
export function versionOf(
  m: ChatMessage,
  versions: Record<number, VersionInfo>,
): VersionInfo | null {
  for (const id of [m.id, ...m.rowIds]) {
    if (id !== null && versions[id]) return versions[id];
  }
  return null;
}

/** The plain text of an answer: its text parts joined (copy, grounding offsets). */
export function answerText(m: ChatMessage): string {
  if (m.role === 'user') return m.text;
  return m.parts
    .filter((p): p is Extract<AnswerPart, { kind: 'text' }> => p.kind === 'text')
    .map((p) => p.text)
    .join('\n\n');
}

function replaceAt<T>(list: readonly T[], index: number, item: T): T[] {
  const copy = list.slice();
  copy[index] = item;
  return copy;
}

function findAnswer(state: ChatState, runId: string | undefined): number {
  if (state.run && (!runId || runId === state.run.runId)) {
    const i = state.messages.findIndex((m) => m.key === state.run!.answerKey);
    if (i >= 0) return i;
  }
  if (runId) return state.messages.findIndex((m) => m.role === 'assistant' && m.runId === runId);
  return -1;
}

function updateAnswer(
  state: ChatState,
  runId: string | undefined,
  update: (m: ChatMessage) => ChatMessage,
): ChatState {
  const i = findAnswer(state, runId);
  if (i < 0) return state;
  return { ...state, messages: replaceAt(state.messages, i, update(state.messages[i])) };
}

/**
 * Names the model on a live answer, which the stream does not carry (CHAT-MODEL-10).
 * Info the server sent wins: this only fills an answer that has none.
 */
export function stampAnswerModel(
  state: ChatState,
  runId: string,
  info: Pick<AnswerInfo, 'model' | 'modelLabel' | 'thinking'>,
): ChatState {
  const i = findAnswer(state, runId);
  if (i < 0 || state.messages[i].info?.modelLabel) return state;
  return updateAnswer(state, runId, (m) => ({ ...m, info: { ...m.info, ...info } }));
}

/** Whether a job's end is already shown, so it never shows twice. */
function hasJobReport(state: ChatState, jobId: unknown): boolean {
  const same = (n: Notice): boolean => n.kind === 'job_finished' && n.data?.['jobId'] === jobId;
  return state.notices.some(same) || state.messages.some((m) => m.notices.some(same));
}

function updateAnswerByMessageId(
  state: ChatState,
  messageId: number,
  update: (m: ChatMessage) => ChatMessage,
): ChatState {
  const i = state.messages.findIndex(
    (m) =>
      m.role === 'assistant' &&
      (m.id === messageId ||
        m.rowIds.includes(messageId) ||
        m.parts.some((p) => p.kind === 'text' && p.messageId === messageId)),
  );
  if (i < 0) return state;
  return { ...state, messages: replaceAt(state.messages, i, update(state.messages[i])) };
}

/** The open (still streaming) thinking part, or -1. */
function openThinking(parts: readonly AnswerPart[]): number {
  for (let i = parts.length - 1; i >= 0; i--) {
    const p = parts[i];
    if (p.kind === 'thinking') return p.endedAt === null ? i : -1;
  }
  return -1;
}

/** End the open thinking part: text or a tool started, or the turn ended. */
function closeThinking(parts: AnswerPart[], at: number, stopped = false): AnswerPart[] {
  const i = openThinking(parts);
  if (i < 0) return parts;
  const p = parts[i] as ThinkingPart;
  return replaceAt(parts, i, {
    ...p,
    endedAt: at,
    durationMs: p.durationMs ?? Math.max(0, at - p.startedAt),
    ...(stopped ? { stopped: true } : {}),
  });
}

function thinkingCount(parts: readonly AnswerPart[]): number {
  return parts.filter((p) => p.kind === 'thinking').length;
}

function addToolToAnswer(m: ChatMessage, toolId: string, at?: number): ChatMessage {
  if (m.parts.some((p) => p.kind === 'tools' && p.ids.includes(toolId))) return m;
  const base = at === undefined ? m.parts : closeThinking(m.parts, at);
  const parts = base.map((p) =>
    p.kind === 'text' && p.streaming ? { ...p, streaming: false } : p,
  );
  const last = parts[parts.length - 1];
  if (last?.kind === 'tools') {
    if (last.ids.includes(toolId)) return m;
    parts[parts.length - 1] = { kind: 'tools', ids: [...last.ids, toolId] };
  } else {
    parts.push({ kind: 'tools', ids: [toolId] });
  }
  return { ...m, parts };
}

function upsertTool(
  state: ChatState,
  id: string,
  update: (t: ToolRow) => ToolRow,
  at: number,
): ChatState {
  const existing: ToolRow = state.tools[id] ?? {
    id,
    name: '',
    args: '',
    result: null,
    meta: null,
    startedAt: at,
    endedAt: null,
    widgets: [],
    orderIds: [],
  };
  return { ...state, tools: { ...state.tools, [id]: update(existing) } };
}

/** Make sure the running turn has an answer to write into (tool or text may come first). */
function ensureAnswer(state: ChatState, runId: string | undefined, at: number): ChatState {
  if (findAnswer(state, runId) >= 0 || !state.run) return state;
  const { continues, userMessageId } = state.run;
  const half = continues
    ? state.messages.findIndex((m) => m.role === 'assistant' && m.runId === continues)
    : -1;
  const answer = newMessage({
    key: state.run.answerKey,
    role: 'assistant',
    runId: state.run.runId,
    streaming: true,
    createdAt: at,
    parentId: (half >= 0 ? state.messages[half].id : null) ?? userMessageId,
  });
  // The second half of a paused turn goes under the first, which stays.
  if (half >= 0) return { ...state, messages: [...state.messages.slice(0, half + 1), answer] };
  return { ...state, messages: insertAfterUser(state.messages, state.run.userMessageId, answer) };
}

function insertAfterUser(
  messages: ChatMessage[],
  userMessageId: number,
  answer: ChatMessage,
): ChatMessage[] {
  const i = messages.findIndex((m) => m.role === 'user' && m.id === userMessageId);
  if (i < 0) return [...messages, answer];
  // A new run answers this user message: whatever followed it belongs to another branch.
  return [...messages.slice(0, i + 1), answer];
}

function finishRun(state: ChatState, at: number): ChatState {
  const messages = state.messages.map((m) =>
    m.streaming || openThinking(m.parts) >= 0
      ? {
          ...m,
          streaming: false,
          parts: closeThinking(m.parts, at, m.ending === 'stopped' || m.error !== null).map((p) =>
            p.kind === 'text' && p.streaming ? { ...p, streaming: false } : p,
          ),
          textEndedAt: m.textEndedAt ?? at,
        }
      : m,
  );
  const needsRefetch =
    state.needsRefetch || ['edit', 'regenerate', 'retry'].includes(state.run?.kind ?? '');
  return {
    ...state,
    messages,
    run: null,
    status: null,
    usage: null,
    stopAck: null,
    needsRefetch,
  };
}

/** The ending summary of a finished turn (C-LIVE-2). */
function summaryOf(
  state: ChatState,
  usage: RunUsage | undefined,
  at: number,
  changes: number,
): TurnSummary | null {
  const run = state.run;
  if (!run) return null;
  const tokens = usage?.completionTokens ?? state.usage?.completionTokens ?? null;
  return {
    elapsedMs: usage?.elapsedMs ?? Math.max(0, at - run.startedAt),
    steps: run.steps ?? usage?.modelCalls ?? null,
    ...(usage?.toolSteps != null ? { toolSteps: usage.toolSteps } : {}),
    completionTokens: tokens,
    tokensPerSecond: usage?.tokensPerSecond ?? state.usage?.tokensPerSecond ?? null,
    changes,
  };
}

/**
 * A turn paused for an update goes on as a new run: its first half loses the
 * "Paused" line, and an answer that had nothing yet makes room.
 */
function continued(
  messages: readonly ChatMessage[],
  parentRunId: string | undefined,
): ChatMessage[] {
  return messages.flatMap((m) => {
    if (!parentRunId || m.runId !== parentRunId || m.ending !== 'paused_update') return [m];
    return m.parts.length ? [{ ...m, ending: null }] : [];
  });
}

/**
 * The pure reducer over the AG-UI events of Appendix A (spec 9.2). Events at
 * or below `lastSeq` are replays and are ignored, so a reattach never shows
 * text twice (CHAT-FAIL-4). Order comes from the server's seq, never the
 * device clock (CHAT-FAIL-23).
 */
export function reduce(state: ChatState, event: AssistantStreamEvent): ChatState {
  const isHeartbeat = event.type === 'CUSTOM' && event.name === 'stonks.heartbeat';
  if (isHeartbeat) {
    return { ...state, offsetMs: event.value.serverTime - Date.now() };
  }
  if (event.seq > 0 && event.seq <= state.lastSeq) return state;
  const s: ChatState = event.seq > 0 ? { ...state, lastSeq: event.seq } : state;
  const at = event.timestamp;

  switch (event.type) {
    case 'RUN_STARTED': {
      const answerKey = `r:${event.runId}`;
      const run: RunState = {
        runId: event.runId,
        kind: event.input.kind,
        startedAt: at,
        userMessageId: event.input.userMessageId,
        answerKey,
      };
      const parent = event.input.parentRunId;
      if (s.messages.some((m) => m.runId === parent && m.ending === 'paused_update'))
        run.continues = parent;
      // A held or failed bubble for this user message is now sent.
      const messages = continued(s.messages, parent).map((m) =>
        m.role === 'user' && m.id === event.input.userMessageId && m.local
          ? { ...m, local: null }
          : m,
      );
      const withRun: ChatState = {
        ...s,
        messages,
        run,
        interrupts: [],
        status: { phase: 'queued', startedAt: at },
        usage: null,
        plan: null,
        stopAck: null,
        watchedRunId: event.runId,
      };
      return ensureAnswer(withRun, event.runId, at);
    }

    case 'TEXT_MESSAGE_START': {
      const s2 = ensureAnswer(s, event.runId, at);
      return updateAnswer(s2, event.runId, (m) => {
        if (m.parts.some((p) => p.kind === 'text' && p.messageId === event.messageId)) return m;
        const parts = [
          ...closeThinking(m.parts, at),
          { kind: 'text' as const, messageId: event.messageId, text: '', streaming: true },
        ];
        return { ...m, id: m.id ?? event.messageId, parts, streaming: true };
      });
    }

    case 'TEXT_MESSAGE_CONTENT': {
      const s2 = ensureAnswer(s, event.runId, at);
      return updateAnswer(s2, event.runId, (m) => {
        let parts = closeThinking(m.parts, at);
        const i = parts.findIndex((p) => p.kind === 'text' && p.messageId === event.messageId);
        if (i < 0) {
          parts = [
            ...parts,
            { kind: 'text', messageId: event.messageId, text: event.delta, streaming: true },
          ];
        } else {
          const p = parts[i] as Extract<AnswerPart, { kind: 'text' }>;
          parts = replaceAt(parts, i, { ...p, text: p.text + event.delta, streaming: true });
        }
        return { ...m, id: m.id ?? event.messageId, parts };
      });
    }

    case 'TEXT_MESSAGE_END':
      return updateAnswer(s, event.runId, (m) => ({
        ...m,
        parts: m.parts.map((p) =>
          p.kind === 'text' && p.messageId === event.messageId ? { ...p, streaming: false } : p,
        ),
        textEndedAt: at,
      }));

    case 'REASONING_START':
    case 'REASONING_MESSAGE_START': {
      // One thinking part per model call that reasons, in arrival order (spec 4.4).
      const segment = (event as unknown as LiveReasoningExtras).segment;
      const s2 = ensureAnswer(s, event.runId, at);
      return updateAnswer(s2, event.runId, (m) => {
        const open = openThinking(m.parts);
        if (open >= 0) {
          const p = m.parts[open] as ThinkingPart;
          if (segment === undefined || segment === p.segment) return m;
        }
        if (
          segment !== undefined &&
          m.parts.some((p) => p.kind === 'thinking' && p.segment === segment)
        )
          return m;
        return { ...m, parts: [...closeThinking(m.parts, at), newThinking(m, segment, at)] };
      });
    }

    case 'REASONING_MESSAGE_CONTENT': {
      const s2 = ensureAnswer(s, event.runId, at);
      return updateAnswer(s2, event.runId, (m) => {
        let parts = m.parts;
        let i = openThinking(parts);
        if (i < 0) {
          parts = [...parts, newThinking(m, undefined, at)];
          i = parts.length - 1;
        }
        const p = parts[i] as ThinkingPart;
        return { ...m, parts: replaceAt(parts, i, { ...p, text: p.text + event.delta }) };
      });
    }

    case 'REASONING_MESSAGE_END':
    case 'REASONING_END': {
      const extras = event as unknown as LiveReasoningExtras;
      return updateAnswer(s, event.runId, (m) => {
        const i = openThinking(m.parts);
        if (i < 0) return m;
        const p = m.parts[i] as ThinkingPart;
        if (extras.segment !== undefined && extras.segment !== p.segment) return m;
        const durationMs = extras.durationMs ?? Math.max(0, at - p.startedAt);
        return { ...m, parts: replaceAt(m.parts, i, { ...p, endedAt: at, durationMs }) };
      });
    }

    case 'TOOL_CALL_START': {
      const s2 = upsertTool(
        ensureAnswer(s, event.runId, at),
        event.toolCallId,
        (t) => ({ ...t, name: event.toolCallName, startedAt: at }),
        at,
      );
      return updateAnswer(s2, event.runId, (m) => addToolToAnswer(m, event.toolCallId, at));
    }

    case 'TOOL_CALL_ARGS':
      return upsertTool(s, event.toolCallId, (t) => ({ ...t, args: t.args + event.delta }), at);

    case 'TOOL_CALL_END':
      return s;

    case 'TOOL_CALL_RESULT':
      return upsertTool(
        s,
        event.toolCallId,
        (t) => ({ ...t, result: event.content, endedAt: t.endedAt ?? at }),
        at,
      );

    case 'STEP_STARTED':
      return s.run ? { ...s, run: { ...s.run, steps: (s.run.steps ?? 0) + 1 } } : s;

    case 'STEP_FINISHED':
      return s;

    case 'RUN_FINISHED': {
      const usage = (event as unknown as { usage?: RunUsage }).usage;
      let s2 = updateAnswer(s, event.runId, (m) => ({
        ...m,
        id: m.id ?? event.result.assistantMessageId,
        ending: event.result.ending,
        summary:
          event.outcome === 'success' && event.result.ending === 'answered'
            ? summaryOf(s, usage, at, m.outcome?.changes.length ?? 0)
            : m.summary,
      }));
      if (event.outcome === 'interrupt' && event.interrupts?.length) {
        s2 = { ...s2, interrupts: event.interrupts };
      }
      return finishRun(s2, at);
    }

    case 'RUN_ERROR': {
      const runId = event.runId ?? s.run?.runId;
      const s2 = updateAnswer(ensureAnswer(s, runId, at), runId, (m) => ({
        ...m,
        error: {
          code: event.code,
          message: event.message,
          retryAfterMs: event.retryAfterMs,
          partialKept: event.partialKept,
        },
      }));
      return finishRun(s2, at);
    }

    case 'CUSTOM':
      return reduceCustom(s, event, at);
  }
  return s;
}

function reduceCustom(
  s: ChatState,
  event: Extract<AssistantStreamEvent, { type: 'CUSTOM' }>,
  at: number,
): ChatState {
  switch (event.name) {
    case 'stonks.status':
      return s.run || event.value.phase === 'queued' ? { ...s, status: event.value } : s;
    case 'stonks.tool_meta': {
      const meta = event.value;
      const s2 = upsertTool(
        s,
        meta.toolCallId,
        (t) => ({
          ...t,
          name: t.name || meta.tool,
          meta,
          startedAt: (meta as LiveToolMeta).startedAt ?? t.startedAt,
          endedAt:
            meta.status === 'running' || meta.status === 'waiting' ? null : (t.endedAt ?? at),
          progress: meta.status === 'running' ? (t.progress ?? null) : null,
        }),
        at,
      );
      const owner = findAnswer(s2, event.runId);
      if (owner < 0) return s2;
      return updateAnswer(s2, event.runId, (m) => addToolToAnswer(m, meta.toolCallId, at));
    }
    case 'stonks.widget': {
      const w = event.value;
      return upsertTool(
        s,
        w.toolCallId,
        (t) => ({ ...t, widgets: [...t.widgets.filter((x) => x.kind !== w.kind), w] }),
        at,
      );
    }
    case 'stonks.suggested_order': {
      const o = event.value;
      const s2 = upsertTool(
        s,
        o.toolCallId,
        (t) => ({
          ...t,
          orderIds: t.orderIds.includes(o.draftId) ? t.orderIds : [...t.orderIds, o.draftId],
        }),
        at,
      );
      return { ...s2, orders: { ...s2.orders, [o.draftId]: o } };
    }
    case 'stonks.order_status': {
      const v = event.value;
      const existing = s.orders[v.draftId];
      if (!existing) return s;
      return {
        ...s,
        orders: {
          ...s.orders,
          [v.draftId]: {
            ...existing,
            status: v.status,
            replacedByVersion: v.replacedByVersion ?? existing.replacedByVersion,
            replacedBy: v.replacedBy ?? existing.replacedBy,
          },
        },
      };
    }
    case 'stonks.grounding':
      return updateAnswerByMessageId(s, event.value.messageId, (m) => ({
        ...m,
        grounding: event.value,
      }));
    case 'stonks.notice': {
      const n = event.value;
      // The stored answer can already hold it when the event comes (CHAT-FAIL-37).
      if (n.kind === 'job_finished' && hasJobReport(s, n.data?.['jobId'])) return s;
      if (n.messageId !== undefined) {
        const next = updateAnswerByMessageId(s, n.messageId, (m) => ({
          ...m,
          notices: [...m.notices, n],
        }));
        if (next !== s) return next;
      }
      const inRun = findAnswer(s, event.runId);
      if (inRun >= 0 && event.runId) {
        return updateAnswer(s, event.runId, (m) => ({ ...m, notices: [...m.notices, n] }));
      }
      return { ...s, notices: [...s.notices, n] };
    }
    case 'stonks.outcome':
      return updateAnswer(s, event.value.runId, (m) => ({ ...m, outcome: event.value }));
    case 'stonks.follow_ups': {
      const items = event.value.items;
      const next = updateAnswerByMessageId(s, event.value.messageId, (m) => ({
        ...m,
        followUps: items,
      }));
      if (next !== s || !event.runId) return next;
      return updateAnswer(s, event.runId, (m) => ({ ...m, followUps: items }));
    }
    case 'stonks.queue':
      return { ...s, queue: withUnsentRows(event.value, s.queue) };
    case 'stonks.conversation': {
      const v = event.value;
      const needsRefetch = s.needsRefetch || (v.activeLeafId !== undefined && !s.run);
      return { ...s, conversation: { ...s.conversation, ...v }, needsRefetch };
    }
    case 'stonks.user_message':
      return addUserEcho(s, event.value);
    case 'stonks.reset':
      return { ...s, reset: event.value.reason };
    case 'stonks.heartbeat':
      return s;
  }
  return reduceLive(s, event as unknown as LiveCustom, at);
}

type LiveCustom =
  | { name: 'stonks.usage'; value: LiveUsage; runId?: string }
  | { name: 'stonks.tool_progress'; value: ToolProgress; runId?: string }
  | { name: 'stonks.plan'; value: Plan; runId?: string }
  | { name: 'stonks.stop_ack'; value: StopAck; runId?: string };

/** The live layer's custom events (spec 3.4). Unknown names are dropped. */
function reduceLive(s: ChatState, event: LiveCustom, at: number): ChatState {
  switch (event.name) {
    case 'stonks.usage':
      return s.run ? { ...s, usage: event.value } : s;
    case 'stonks.tool_progress': {
      const v = event.value;
      if (!s.tools[v.toolCallId]) return s;
      return upsertTool(
        s,
        v.toolCallId,
        (t) => ({ ...t, progress: { message: v.message, pct: v.pct } }),
        at,
      );
    }
    case 'stonks.plan':
      return { ...s, plan: { runId: event.value.runId, items: [...event.value.items] } };
    case 'stonks.stop_ack': {
      const v = event.value;
      if (!s.run || (v.runId && v.runId !== s.run.runId)) return s;
      return {
        ...s,
        stopAck: v,
        status: { phase: v.writeRunning ? 'finishing_write' : 'stopping', startedAt: at },
      };
    }
  }
  return s;
}

function newThinking(m: ChatMessage, segment: number | undefined, at: number): ThinkingPart {
  return {
    kind: 'thinking',
    segment: segment ?? thinkingCount(m.parts),
    text: '',
    startedAt: at,
    endedAt: null,
    durationMs: null,
  };
}

function addUserEcho(
  s: ChatState,
  v: {
    messageId: number;
    clientMessageId: string;
    parentId: number | null;
    text: string;
    attachmentIds: string[];
    createdAt: number;
  },
): ChatState {
  const i = s.messages.findIndex(
    (m) => m.role === 'user' && (m.id === v.messageId || m.clientMessageId === v.clientMessageId),
  );
  if (i >= 0) {
    const m = s.messages[i];
    return {
      ...s,
      messages: replaceAt(s.messages, i, {
        ...m,
        id: v.messageId,
        parentId: v.parentId,
        createdAt: v.createdAt,
        local: null,
      }),
    };
  }
  const msg = newMessage({
    key: `c:${v.clientMessageId}`,
    role: 'user',
    id: v.messageId,
    parentId: v.parentId,
    text: v.text,
    clientMessageId: v.clientMessageId,
    attachmentIds: v.attachmentIds,
    createdAt: v.createdAt,
  });
  // Place it after its parent (a branch from another device replaces what followed).
  const p = v.parentId === null ? -1 : s.messages.findIndex((m) => m.id === v.parentId);
  const messages = p >= 0 ? [...s.messages.slice(0, p + 1), msg] : [...s.messages, msg];
  // Queue items with this client id have started.
  const queue = {
    ...s.queue,
    items: s.queue.items.filter((q) => q.clientMessageId !== v.clientMessageId),
  };
  return { ...s, messages, queue };
}

/** Optimistic user bubble (CHAT-CONV-19): shown at once, replaced by the server echo. */
export function addLocalUser(
  s: ChatState,
  m: {
    clientMessageId: string;
    text: string;
    attachmentIds: string[];
    contextRefs: ContextRefChip[];
    at: number;
    local: LocalSendState;
    parentId: number | null;
    replaceFromId?: number | null;
    heldFor?: string;
  },
): ChatState {
  let messages = s.messages;
  if (m.replaceFromId != null) {
    const i = messages.findIndex((x) => x.id === m.replaceFromId);
    if (i >= 0) messages = messages.slice(0, i);
  }
  const existing = messages.findIndex((x) => x.clientMessageId === m.clientMessageId);
  const msg = newMessage({
    key: `c:${m.clientMessageId}`,
    role: 'user',
    text: m.text,
    clientMessageId: m.clientMessageId,
    attachmentIds: m.attachmentIds,
    contextRefs: m.contextRefs,
    createdAt: m.at,
    local: m.local,
    parentId: m.parentId,
  });
  if (m.heldFor) msg.heldFor = m.heldFor;
  if (existing >= 0) return { ...s, messages: replaceAt(messages, existing, msg) };
  return { ...s, messages: [...messages, msg] };
}

export function setLocal(
  s: ChatState,
  clientMessageId: string,
  local: LocalSendState | null,
  id?: number,
): ChatState {
  const i = s.messages.findIndex((m) => m.clientMessageId === clientMessageId);
  if (i < 0) return s;
  const m = s.messages[i];
  return { ...s, messages: replaceAt(s.messages, i, { ...m, local, id: id ?? m.id }) };
}

/** The turn a send started, as the server answered it (`SendResult.turn`). */
export interface SentTurn {
  id: string;
  kind: string;
  status: string;
}

const LIVE_TURN = new Set(['running', 'waiting', 'queued']);

/**
 * Start the run as soon as the send is accepted, before RUN_STARTED arrives,
 * so the status line and Stop show at once (CHAT-STREAM-4). Without it a slow
 * or stuck stream left the page with no feedback at all (incident 2026-12-08).
 * RUN_STARTED for the same run then takes over; a refetch with no running
 * turn clears it.
 */
export function startSentRun(
  s: ChatState,
  turn: SentTurn | null | undefined,
  userMessageId: number | null | undefined,
  at: number,
): ChatState {
  if (!turn || s.run || !LIVE_TURN.has(turn.status) || !userMessageId) return s;
  return {
    ...s,
    run: {
      runId: turn.id,
      kind: turn.kind,
      startedAt: at,
      userMessageId,
      answerKey: `r:${turn.id}`,
    },
    status: null,
  };
}

/**
 * A change the person undid (CHAT-TOOL-9): its row and the turn's change list
 * stop offering Undo and say it was undone. The server stored the same.
 */
export function markUndone(s: ChatState, toolCallId: string): ChatState {
  const row = s.tools[toolCallId];
  const change = row?.meta?.change;
  const tools =
    row?.meta && change
      ? {
          ...s.tools,
          [toolCallId]: {
            ...row,
            meta: { ...row.meta, change: { ...change, undo: false, undone: true } },
          },
        }
      : s.tools;
  const messages = s.messages.map((m) =>
    m.outcome?.changes.some((c) => c.toolCallId === toolCallId)
      ? {
          ...m,
          outcome: {
            ...m.outcome,
            changes: m.outcome.changes.map((c) =>
              c.toolCallId === toolCallId ? { ...c, undo: false, undone: true } : c,
            ),
          },
        }
      : m,
  );
  return { ...s, tools, messages };
}

export function removeLocal(s: ChatState, clientMessageId: string): ChatState {
  return {
    ...s,
    messages: s.messages.filter((m) => !(m.clientMessageId === clientMessageId && m.id === null)),
  };
}

/** Optimistic queue row while the POST is in flight (CHAT-QUEUE-1). */
export function addLocalQueueItem(s: ChatState, item: QueueItem): ChatState {
  if (s.queue.items.some((q) => q.clientMessageId === item.clientMessageId)) return s;
  return { ...s, queue: { ...s.queue, items: [...s.queue.items, item] } };
}

/**
 * A server snapshot of the queue, plus the rows whose send has not answered
 * yet: the server may not have them, and a row that comes and goes renumbers
 * the others under the person's finger (CHAT-QUEUE-1). Sends go one at a time,
 * so those rows always follow the ones the server has.
 */
export function withUnsentRows(snapshot: QueueSnapshot, shown: QueueSnapshot): QueueSnapshot {
  const known = new Set(snapshot.items.map((q) => q.clientMessageId));
  const unsent = shown.items.filter(
    (q) => q.id.startsWith('local:') && !known.has(q.clientMessageId),
  );
  return unsent.length ? { ...snapshot, items: [...snapshot.items, ...unsent] } : snapshot;
}

/** The server's row takes the place of its local one, or joins at the end. */
export function settleQueueItem(s: ChatState, item: QueueItem): ChatState {
  const i = s.queue.items.findIndex((q) => q.clientMessageId === item.clientMessageId);
  const items = i >= 0 ? replaceAt(s.queue.items, i, item) : [...s.queue.items, item];
  return { ...s, queue: { ...s.queue, items } };
}

// ---- Detail (REST) to state --------------------------------------------------

export interface DetailMessage {
  id: number;
  parentId?: number | null;
  role: 'user' | 'assistant' | 'tool' | 'system';
  content: string;
  status?: string;
  reasoning?: string | null;
  reasoningMs?: number | null;
  toolCalls?: { id: string; name: string; arguments: Record<string, unknown> }[];
  toolCallId?: string | null;
  toolName?: string | null;
  attachments?: { id: string; kind?: string; name?: string; sizeBytes?: number }[];
  contextRefs?: { kind: string; id: string; label: string; gone?: boolean }[];
  meta?: Record<string, unknown>;
  feedback?: 'up' | 'down' | null;
  turnId?: string | null;
  clientMessageId?: string | null;
  createdAt: string;
}

export interface DetailLike {
  id: string;
  lastSeq?: number;
  messages: DetailMessage[];
  versions?: VersionInfo[];
  queue: { conversationId: string; items: unknown[]; hold?: QueueSnapshot['hold'] };
  pendingInterrupt?: {
    id: string;
    reason: 'confirm' | 'question';
    toolCallId: string;
    expiresAt: number;
    payload: Record<string, unknown>;
  } | null;
  runningTurn?: LiveRunningTurn | null;
  thinking?: boolean;
  model?: string | null;
  askBeforeChange?: boolean;
  title?: string;
}

function asArray<T>(v: unknown): T[] {
  return Array.isArray(v) ? (v as T[]) : [];
}

/**
 * Put a stored answer's thinking segments back among its parts: each after
 * the part index it followed while streaming (-1: first). Parts that are
 * thinking already are rebuilt from the segments.
 */
function withStoredSegments(
  parts: AnswerPart[],
  segments: StoredReasoningSegment[] | undefined,
  at: number,
): AnswerPart[] {
  if (!segments?.length) return parts;
  const work = parts.filter((p) => p.kind !== 'thinking');
  const sorted = [...segments].sort((a, b) => a.segment - b.segment);
  const out: AnswerPart[] = [];
  const think = (seg: StoredReasoningSegment): ThinkingPart => ({
    kind: 'thinking',
    segment: seg.segment,
    text: seg.text,
    startedAt: at - (seg.durationMs ?? 0),
    endedAt: at,
    durationMs: seg.durationMs ?? null,
  });
  for (let i = -1; i < work.length; i++) {
    if (i >= 0) out.push(work[i]);
    for (const seg of sorted) if (seg.afterPartIndex === i) out.push(think(seg));
  }
  for (const seg of sorted) if (seg.afterPartIndex >= work.length) out.push(think(seg));
  return out;
}

function attachmentRef(a: {
  id: string;
  kind?: string;
  name?: string;
  sizeBytes?: number;
}): AttachmentRef {
  const kind: ChipKind = a.kind === 'image' || a.kind === 'video' ? a.kind : 'text';
  return { id: a.id, kind, name: a.name ?? '', sizeBytes: a.sizeBytes ?? 0 };
}

/**
 * Build the state from `GET /conversations/{id}`. Assistant message meta may
 * carry the turn's recorded tool metas, widgets, orders, grounding, outcome,
 * notices, ending and info (spec 6.5); anything missing just does not render.
 */
export function fromDetail(detail: DetailLike, previous?: ChatState): ChatState {
  const base = initialState(detail.id);
  const tools: Record<string, ToolRow> = {};
  const orders: Record<string, SuggestedOrder> = {};
  const messages: ChatMessage[] = [];
  const storedSegments = new Map<string, StoredReasoningSegment[]>();
  const results = new Map<string, string>();
  for (const m of detail.messages) {
    if (m.role === 'tool' && m.toolCallId) results.set(m.toolCallId, m.content);
  }
  for (const m of detail.messages) {
    const at = Date.parse(m.createdAt) || 0;
    if (m.role === 'user') {
      messages.push(
        newMessage({
          key: m.clientMessageId ? `c:${m.clientMessageId}` : `m:${m.id}`,
          role: 'user',
          id: m.id,
          parentId: m.parentId ?? null,
          text: m.content,
          clientMessageId: m.clientMessageId ?? null,
          attachmentIds: (m.attachments ?? []).map((a) => a.id),
          attachmentRefs: (m.attachments ?? []).map(attachmentRef),
          contextRefs: m.contextRefs ?? [],
          createdAt: at,
          feedback: m.feedback ?? null,
        }),
      );
      continue;
    }
    if (m.role !== 'assistant') continue;
    const meta = m.meta ?? {};
    const toolIds: string[] = [];
    for (const call of m.toolCalls ?? []) {
      toolIds.push(call.id);
      tools[call.id] = {
        id: call.id,
        name: call.name,
        args: JSON.stringify(call.arguments ?? {}),
        result: results.get(call.id) ?? null,
        meta: null,
        startedAt: at,
        endedAt: at,
        widgets: [],
        orderIds: [],
      };
    }
    for (const tm of asArray<ToolMeta>(meta['tools'])) {
      if (!tools[tm.toolCallId]) {
        toolIds.push(tm.toolCallId);
        tools[tm.toolCallId] = {
          id: tm.toolCallId,
          name: tm.tool,
          args: '',
          result: results.get(tm.toolCallId) ?? null,
          meta: null,
          startedAt: at,
          endedAt: at,
          widgets: [],
          orderIds: [],
        };
      }
      tools[tm.toolCallId] = { ...tools[tm.toolCallId], meta: tm };
    }
    for (const w of asArray<Widget>(meta['widgets'])) {
      if (tools[w.toolCallId]) tools[w.toolCallId].widgets.push(w);
    }
    for (const o of asArray<SuggestedOrder>(meta['suggestedOrders'])) {
      orders[o.draftId] = o;
      if (tools[o.toolCallId]) tools[o.toolCallId].orderIds.push(o.draftId);
    }
    // Consecutive assistant rows of one turn (tool step, then text) read as one answer.
    const prev = messages[messages.length - 1];
    const sameTurn = prev?.role === 'assistant' && m.turnId && prev.runId === m.turnId;
    const target =
      sameTurn && prev
        ? prev
        : newMessage({
            key: `m:${m.id}`,
            role: 'assistant',
            id: m.id,
            parentId: m.parentId ?? null,
            runId: m.turnId ?? null,
            createdAt: at,
            feedback: m.feedback ?? null,
          });
    let parts = [...target.parts];
    const segments = asArray<StoredReasoningSegment>(meta['reasoningSegments']);
    const pending = sameTurn && prev ? (storedSegments.get(prev.key) ?? []) : [];
    if (segments.length)
      storedSegments.set(sameTurn && prev ? prev.key : `m:${m.id}`, [...pending, ...segments]);
    else if (m.reasoning) {
      // An older server stored one reasoning text per row: it reads before that row's work.
      parts.push({
        kind: 'thinking',
        segment: thinkingCount(parts),
        text: m.reasoning,
        startedAt: at - (m.reasoningMs ?? 0),
        endedAt: at,
        durationMs: m.reasoningMs ?? null,
        ...(m.status === 'stopped' ? { stopped: true } : {}),
      });
    }
    if (toolIds.length) {
      const last = parts[parts.length - 1];
      if (last?.kind === 'tools')
        parts[parts.length - 1] = { kind: 'tools', ids: [...last.ids, ...toolIds] };
      else parts.push({ kind: 'tools', ids: toolIds });
    }
    if (m.content) parts.push({ kind: 'text', messageId: m.id, text: m.content, streaming: false });
    parts = withStoredSegments(
      parts,
      storedSegments.get(sameTurn && prev ? prev.key : `m:${m.id}`),
      at,
    );
    const carried = m.turnId ? previous?.messages.find((x) => x.runId === m.turnId)?.summary : null;
    const updated: ChatMessage = {
      ...target,
      id: sameTurn ? m.id : target.id,
      parts,
      summary: target.summary ?? carried ?? null,
      ending:
        (meta['ending'] as Ending | undefined) ??
        (m.status === 'stopped'
          ? 'stopped'
          : m.status === 'interrupted'
            ? 'interrupted'
            : target.ending),
      error: (meta['error'] as ChatMessage['error']) ?? target.error,
      grounding: (meta['grounding'] as Grounding | undefined) ?? target.grounding,
      outcome: (meta['outcome'] as Outcome | undefined) ?? target.outcome,
      notices: [...target.notices, ...asArray<Notice>(meta['notices'])],
      followUps: meta['followUps'] ? asArray<FollowUp>(meta['followUps']) : target.followUps,
      info: (meta['info'] as AnswerInfo | undefined) ?? target.info,
      textEndedAt: at,
      feedback: m.feedback ?? target.feedback,
      rowIds: [...target.rowIds, m.id],
    };
    if (sameTurn) messages[messages.length - 1] = updated;
    else messages.push(updated);
  }
  const versions: Record<number, VersionInfo> = {};
  for (const v of detail.versions ?? []) versions[v.messageId] = v;
  const interrupt = detail.pendingInterrupt;
  return {
    ...base,
    lastSeq: Math.max(detail.lastSeq ?? 0, 0),
    offsetMs: previous?.offsetMs ?? 0,
    messages,
    tools,
    orders: { ...(previous?.orders ?? {}), ...orders },
    queue: {
      conversationId: detail.queue.conversationId,
      items: detail.queue.items as QueueItem[],
      hold: detail.queue.hold ?? null,
    },
    interrupts: interrupt
      ? [
          {
            id: interrupt.id,
            reason: interrupt.reason,
            toolCallId: interrupt.toolCallId,
            expiresAt: interrupt.expiresAt,
            payload: interrupt.payload as unknown as Interrupt['payload'],
          },
        ]
      : [],
    versions,
    plan: previous?.plan ?? null,
    watchedRunId: previous?.watchedRunId ?? null,
    conversation: {
      ...(previous?.conversation ?? {}),
      thinking: detail.thinking,
      model: detail.model ?? null,
      askBeforeChange: detail.askBeforeChange,
      title: detail.title,
    },
  };
}

/** Older messages for the top loader: prepended in front of the loaded ones (CHAT-STATE-5). */
export function prependPage(s: ChatState, older: ChatState): ChatState {
  const known = new Set(s.messages.map((m) => m.key));
  const front = older.messages.filter((m) => !known.has(m.key));
  return {
    ...s,
    messages: [...front, ...s.messages],
    tools: { ...older.tools, ...s.tools },
    orders: { ...older.orders, ...s.orders },
    versions: { ...older.versions, ...s.versions },
  };
}
