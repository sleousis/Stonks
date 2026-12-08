import type {
  AssistantStreamEvent,
  ConversationChange,
  Ending,
  ErrorCode,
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
}

export type AnswerPart =
  | { kind: 'text'; messageId: number; text: string; streaming: boolean }
  | { kind: 'tools'; ids: string[] };

export type LocalSendState = 'sending' | 'failed' | 'held_uploads' | 'held_offline' | 'held_model';

export interface ContextRefChip {
  kind: string;
  id: string;
  label: string;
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
  contextRefs: ContextRefChip[];
  local: LocalSendState | null;
  /** The model a held message waits for (CHAT-MODEL-8). */
  heldFor?: string;
  runId: string | null;
  streaming: boolean;
  parts: AnswerPart[];
  reasoning: { text: string; startedAt: number; endedAt: number | null } | null;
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
  status: StatusValue | null;
  queue: QueueSnapshot;
  interrupts: Interrupt[];
  versions: Record<number, VersionInfo>;
  conversation: ConversationChange;
  notices: Notice[];
  reset: null | 'buffer_expired' | 'deleted';
  /** True once a run finished whose kind needs a fresh detail (edit, regenerate, version switch). */
  needsRefetch: boolean;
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
    contextRefs: [],
    local: null,
    runId: null,
    streaming: false,
    parts: [],
    reasoning: null,
    ending: null,
    error: null,
    textEndedAt: null,
    grounding: null,
    outcome: null,
    notices: [],
    feedback: null,
    info: null,
    rowIds: [],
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

function updateAnswerByMessageId(
  state: ChatState,
  messageId: number,
  update: (m: ChatMessage) => ChatMessage,
): ChatState {
  const i = state.messages.findIndex(
    (m) =>
      m.role === 'assistant' &&
      (m.id === messageId || m.parts.some((p) => p.kind === 'text' && p.messageId === messageId)),
  );
  if (i < 0) return state;
  return { ...state, messages: replaceAt(state.messages, i, update(state.messages[i])) };
}

function addToolToAnswer(m: ChatMessage, toolId: string): ChatMessage {
  const parts = m.parts.map((p) =>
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
  const answer = newMessage({
    key: state.run.answerKey,
    role: 'assistant',
    runId: state.run.runId,
    streaming: true,
    createdAt: at,
    parentId: state.run.userMessageId,
  });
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
    m.streaming
      ? {
          ...m,
          streaming: false,
          parts: m.parts.map((p) =>
            p.kind === 'text' && p.streaming ? { ...p, streaming: false } : p,
          ),
          textEndedAt: m.textEndedAt ?? at,
        }
      : m,
  );
  const needsRefetch =
    state.needsRefetch || ['edit', 'regenerate', 'retry'].includes(state.run?.kind ?? '');
  return { ...state, messages, run: null, status: null, needsRefetch };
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
      // A held or failed bubble for this user message is now sent.
      const messages = s.messages.map((m) =>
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
      };
      return ensureAnswer(withRun, event.runId, at);
    }

    case 'TEXT_MESSAGE_START': {
      const s2 = ensureAnswer(s, event.runId, at);
      return updateAnswer(s2, event.runId, (m) => {
        if (m.parts.some((p) => p.kind === 'text' && p.messageId === event.messageId)) return m;
        const parts = [
          ...m.parts,
          { kind: 'text' as const, messageId: event.messageId, text: '', streaming: true },
        ];
        return { ...m, id: m.id ?? event.messageId, parts, streaming: true };
      });
    }

    case 'TEXT_MESSAGE_CONTENT': {
      const s2 = ensureAnswer(s, event.runId, at);
      return updateAnswer(s2, event.runId, (m) => {
        let parts = m.parts;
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
      const s2 = ensureAnswer(s, event.runId, at);
      return updateAnswer(s2, event.runId, (m) =>
        m.reasoning ? m : { ...m, reasoning: { text: '', startedAt: at, endedAt: null } },
      );
    }

    case 'REASONING_MESSAGE_CONTENT': {
      const s2 = ensureAnswer(s, event.runId, at);
      return updateAnswer(s2, event.runId, (m) => ({
        ...m,
        reasoning: {
          text: (m.reasoning?.text ?? '') + event.delta,
          startedAt: m.reasoning?.startedAt ?? at,
          endedAt: null,
        },
      }));
    }

    case 'REASONING_MESSAGE_END':
    case 'REASONING_END':
      return updateAnswer(s, event.runId, (m) =>
        m.reasoning && m.reasoning.endedAt === null
          ? { ...m, reasoning: { ...m.reasoning, endedAt: at } }
          : m,
      );

    case 'TOOL_CALL_START': {
      const s2 = upsertTool(
        ensureAnswer(s, event.runId, at),
        event.toolCallId,
        (t) => ({ ...t, name: event.toolCallName, startedAt: at }),
        at,
      );
      return updateAnswer(s2, event.runId, (m) => addToolToAnswer(m, event.toolCallId));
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
    case 'STEP_FINISHED':
      return s;

    case 'RUN_FINISHED': {
      let s2 = updateAnswer(s, event.runId, (m) => ({
        ...m,
        id: m.id ?? event.result.assistantMessageId,
        ending: event.result.ending,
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
          endedAt:
            meta.status === 'running' || meta.status === 'waiting' ? null : (t.endedAt ?? at),
        }),
        at,
      );
      const owner = findAnswer(s2, event.runId);
      if (owner < 0) return s2;
      return updateAnswer(s2, event.runId, (m) => addToolToAnswer(m, meta.toolCallId));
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
    case 'stonks.queue':
      return { ...s, queue: event.value };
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
  return s;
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
  attachments?: { id: string }[];
  contextRefs?: { kind: string; id: string; label: string }[];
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
  runningTurn?: { id: string; startedAt: string; kind: string } | null;
  thinking?: boolean;
  model?: string | null;
  askBeforeChange?: boolean;
  title?: string;
}

function asArray<T>(v: unknown): T[] {
  return Array.isArray(v) ? (v as T[]) : [];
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
    const parts = [...target.parts];
    if (toolIds.length) {
      const last = parts[parts.length - 1];
      if (last?.kind === 'tools')
        parts[parts.length - 1] = { kind: 'tools', ids: [...last.ids, ...toolIds] };
      else parts.push({ kind: 'tools', ids: toolIds });
    }
    if (m.content) parts.push({ kind: 'text', messageId: m.id, text: m.content, streaming: false });
    const updated: ChatMessage = {
      ...target,
      id: sameTurn ? m.id : target.id,
      parts,
      reasoning: m.reasoning
        ? { text: m.reasoning, startedAt: at - (m.reasoningMs ?? 0), endedAt: at }
        : target.reasoning,
      ending:
        (meta['ending'] as Ending | undefined) ??
        (m.status === 'stopped' ? 'stopped' : target.ending),
      error: (meta['error'] as ChatMessage['error']) ?? target.error,
      grounding: (meta['grounding'] as Grounding | undefined) ?? target.grounding,
      outcome: (meta['outcome'] as Outcome | undefined) ?? target.outcome,
      notices: [...target.notices, ...asArray<Notice>(meta['notices'])],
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
