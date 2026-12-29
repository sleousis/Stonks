import { computed, signal } from '@angular/core';

import type { AssistantStreamEvent, SuggestedOrder, Widget } from '../../../api/assistant-events';
import type {
  AssistantStreamPort,
  StreamFailure,
  StreamHandlers,
} from '../../../api/assistant-stream';
import type {
  AttachmentChip,
  AttachmentsPort,
  ChatPrefs,
  ModelChoice,
  ModelSwitch,
  SendBlock,
  StatusPort,
} from '../contracts';
import { type ChatState, initialState } from './chat-state';

/**
 * Test helpers for CONSOLE-CORE specs (spec 11.3): event builders that match
 * Appendix A, a FakeStream with the same interface as assistant-stream.ts,
 * and fake ports.
 */

let seq = 0;
export function resetSeq(n = 0): void {
  seq = n;
}

type Dist<T> = T extends unknown
  ? Omit<T, 'seq' | 'timestamp'> & { seq?: number; timestamp?: number }
  : never;

export function ev(e: Dist<AssistantStreamEvent>): AssistantStreamEvent {
  const s = e.seq ?? ++seq;
  return { timestamp: 1_765_000_000_000 + s * 10, ...e, seq: s } as AssistantStreamEvent;
}

export const T0 = 1_765_000_000_000;

/** A whole plain answer: run, text in deltas, end, grounding, outcome, finished. */
export function answerScript(
  runId: string,
  userMessageId: number,
  assistantId: number,
  deltas: string[],
): AssistantStreamEvent[] {
  return [
    ev({
      type: 'RUN_STARTED',
      threadId: 'cnv_1',
      runId,
      input: { userMessageId, kind: 'message' },
    }),
    ev({
      type: 'CUSTOM',
      name: 'stonks.status',
      value: { phase: 'writing', startedAt: T0 },
      runId,
    }),
    ev({ type: 'TEXT_MESSAGE_START', messageId: assistantId, role: 'assistant', runId }),
    ...deltas.map((delta) =>
      ev({ type: 'TEXT_MESSAGE_CONTENT', messageId: assistantId, delta, runId }),
    ),
    ev({ type: 'TEXT_MESSAGE_END', messageId: assistantId, runId }),
    ev({
      type: 'RUN_FINISHED',
      threadId: 'cnv_1',
      runId,
      outcome: 'success',
      result: { ending: 'answered', assistantMessageId: assistantId },
    }),
  ];
}

export function toolScript(
  runId: string,
  toolCallId: string,
  parentMessageId: number,
): AssistantStreamEvent[] {
  return [
    ev({ type: 'TOOL_CALL_START', toolCallId, toolCallName: 'get_prices', parentMessageId, runId }),
    ev({ type: 'TOOL_CALL_ARGS', toolCallId, delta: '{"ticker":"AAPL.US"}', runId }),
    ev({ type: 'TOOL_CALL_END', toolCallId, runId }),
    ev({
      type: 'CUSTOM',
      name: 'stonks.tool_meta',
      runId,
      value: { toolCallId, tool: 'get_prices', label: 'Prices', badge: 'reads', status: 'running' },
    }),
    ev({
      type: 'TOOL_CALL_RESULT',
      messageId: parentMessageId,
      toolCallId,
      content: '{"close":189.5}',
      role: 'tool',
      runId,
    }),
    ev({
      type: 'CUSTOM',
      name: 'stonks.tool_meta',
      runId,
      value: {
        toolCallId,
        tool: 'get_prices',
        label: 'Prices',
        badge: 'reads',
        status: 'done',
        durationMs: 420,
      },
    }),
  ];
}

export function order(partial: Partial<SuggestedOrder> = {}): SuggestedOrder {
  return {
    draftId: 'drf_1',
    toolCallId: 'call_o',
    stamp: 'PAPER',
    side: 'buy',
    quantity: 10,
    ticker: 'AAPL.US',
    instrumentName: 'Apple Inc',
    orderType: 'limit',
    limit: 190,
    lastClose: 189.5,
    distancePct: 0.26,
    quoteAsOf: T0 - 60_000,
    notional: 1900,
    instrumentCurrency: 'USD',
    baseCurrency: 'EUR',
    convertedNotional: 1750,
    fxRateDate: '2026-12-05',
    capCurrency: 'EUR',
    maxOrderNotional: 5000,
    remainingDayNotional: 12000,
    portfolioId: 'pf_1',
    portfolioName: 'Core',
    expiresAt: Date.UTC(2026, 11, 5, 14, 42),
    firstExecution: null,
    risk: { passed: true, checks: [{ name: 'Per order cap', ok: true }] },
    haltStatus: 'none',
    sessionWarning: null,
    waitingForTradingRun: false,
    submitWindowOpensAt: null,
    status: 'pending',
    sources: ['call_p'],
    ...partial,
  };
}

export function widget(partial: Partial<Widget> = {}): Widget {
  return {
    toolCallId: 'call_w',
    kind: 'table',
    version: 1,
    data: { columns: ['Ticker', 'Value'], rows: [['AAPL.US', '1,900.00']] },
    fallbackMarkdown: '| Ticker | Value |\n|---|---|\n| AAPL.US | 1,900.00 |',
    ...partial,
  };
}

/** Same interface as FetchAssistantStream; push events and end streams by hand. */
export class FakeStream implements AssistantStreamPort {
  readonly opens: {
    conversationId: string;
    lastSeq: number;
    handlers: StreamHandlers;
    closed: boolean;
  }[] = [];

  open(conversationId: string, lastSeq: number, handlers: StreamHandlers) {
    const entry = { conversationId, lastSeq, handlers, closed: false };
    this.opens.push(entry);
    queueMicrotask(() => !entry.closed && handlers.open?.());
    return { close: () => (entry.closed = true) };
  }

  get current() {
    return this.opens[this.opens.length - 1];
  }

  emit(...events: AssistantStreamEvent[]): void {
    for (const e of events) if (!this.current.closed) this.current.handlers.event(e);
  }

  end(failure: StreamFailure | null = 'network'): void {
    const c = this.current;
    if (!c.closed) {
      c.closed = true;
      c.handlers.ended(failure);
    }
  }
}

export function fakeAttachments(): AttachmentsPort & {
  chipsSig: ReturnType<typeof signal<readonly AttachmentChip[]>>;
  pending: ReturnType<typeof signal<number>>;
  restored: string[][];
  texts: { name: string; text: string }[];
  files: File[];
} {
  const chipsSig = signal<readonly AttachmentChip[]>([]);
  const pending = signal(0);
  const restored: string[][] = [];
  const texts: { name: string; text: string }[] = [];
  const files: File[] = [];
  return {
    chipsSig,
    pending,
    restored,
    texts,
    files,
    chips: () => chipsSig,
    pendingCount: () => pending,
    addFiles: (_k, f) => files.push(...f),
    addText: (_k, name, text) => texts.push({ name, text }),
    takeReady: () => {
      const ids = chipsSig()
        .filter((c) => c.state === 'ready' && c.attachmentId)
        .map((c) => c.attachmentId!);
      chipsSig.set(chipsSig().filter((c) => c.state !== 'ready'));
      return ids;
    },
    restore: (_k, ids) => restored.push([...ids]),
    remove: (_k, id) => chipsSig.set(chipsSig().filter((c) => c.id !== id)),
  };
}

export function fakeStatus(
  partial: { sendBlock?: SendBlock | null; prefs?: Partial<ChatPrefs>; admin?: boolean } = {},
): StatusPort {
  return {
    sendBlock: signal(partial.sendBlock ?? null),
    visionAvailable: signal(true),
    thinkingAvailable: signal(true),
    maxSteps: signal(8),
    envelopeResearchOnly: signal(false),
    prefs: signal({
      singleKeyShortcuts: true,
      timeZone: 'Europe/Berlin',
      locale: 'en-GB',
      ...partial.prefs,
    }),
    isAdmin: signal(partial.admin ?? false),
  };
}

/** A ChatSession stand-in for component specs: real signals, spy methods. */
export function fakeSession(initial: Partial<ChatState> = {}) {
  const state = signal<ChatState>({ ...initialState('cnv_1'), ...initial });
  const s = {
    state,
    messages: computed(() => state().messages),
    isRunning: computed(() => state().run !== null),
    queue: computed(() => state().queue),
    versions: computed(() => state().versions),
    interrupts: computed(() => state().interrupts),
    pendingInterrupt: computed(() => state().interrupts[0] ?? null),
    status: computed(() => state().status),
    returned: signal<{
      text: string;
      attachmentIds: string[];
      quote?: boolean;
      suggestion?: boolean;
    } | null>(null),
    hasMore: signal(false),
    loadingOlder: signal(false),
    olderError: signal<string | null>(null),
    loading: signal(false),
    loadError: signal<string | null>(null),
    connection: signal<'open'>('open'),
    created: signal<string | null>(null),
    stored: signal<string | null>(null),
    title: signal<string | null>(null),
    source: signal<{ conversationId: string; messageId: number | null } | null>(null),
    lastStopFrom: signal<'composer' | 'elsewhere' | null>(null),
    lastStopKey: signal<string | null>(null),
    stopping: signal(false),
    stopError: signal<string | null>(null),
    reopenEdit: signal<{ messageId: number; text: string } | null>(null),
    away: signal<null>(null),
    quiet: signal(false),
    lastDeltaAt: signal(0),
    plan: computed(() => state().plan),
    usage: computed(() => state().usage),
    now: () => T0,
    send: vi.fn(async () => undefined),
    stop: vi.fn(async () => undefined),
    returnQueue: vi.fn(async () => true),
    setThinking: vi.fn(async () => undefined),
    modelId: computed(() => state().conversation.model ?? 'gemma'),
    switchingToMine: computed(() => null),
    setModel: vi.fn(async () => undefined),
    holdQueueItem: vi.fn(async () => undefined),
    releaseQueueItem: vi.fn(async () => undefined),
    handBack: vi.fn(),
    editQueueItem: vi.fn(async () => undefined),
    removeQueueItem: vi.fn(async () => undefined),
    releaseQueue: vi.fn(async () => undefined),
    loadOlder: vi.fn(async () => undefined),
    includeAgain: vi.fn(),
    branchImpact: vi.fn(
      async () =>
        ({ pendingOrders: [], approvedOrders: [], writes: [] }) as {
          pendingOrders: { draftId: string }[];
          approvedOrders: unknown[];
          writes: unknown[];
        },
    ),
    switchVersion: vi.fn(async () => true),
    toolResult: vi.fn(async () => null),
    retrySend: vi.fn(async () => undefined),
    editFailed: vi.fn(),
    cancelHeld: vi.fn(),
    retryTurn: vi.fn(async () => true),
    regenerate: vi.fn(async () => true),
    continueTurn: vi.fn(async () => true),
    keepGoing: vi.fn(async () => true),
    refreshFigures: vi.fn(async () => true),
    resume: vi.fn(async () => true),
    branchToNew: vi.fn(async () => 'cnv_2'),
    feedback: vi.fn(async () => undefined),
    open: vi.fn(async () => undefined),
    quote: vi.fn(),
    suggest: vi.fn(),
    dispose: vi.fn(),
    // ---- keys (composer)
    mode: computed(() => {
      const c = state().conversation;
      return c.mode ?? (c.askBeforeChange === false ? 'auto' : 'ask');
    }),
    setMode: vi.fn(async (mode: 'ask' | 'auto' | 'research') => {
      state.update((st) => ({ ...st, conversation: { ...st.conversation, mode } }));
      return true;
    }),
    newChatMode: vi.fn(),
    newChatTemporary: vi.fn(),
    sendNow: vi.fn(async () => undefined),
    btw: vi.fn(
      async () =>
        ({ text: 'Side answer' }) as { text: string } | { waiting: true } | { error: string },
    ),
    summarizeRange: vi.fn(async () => true),
  };
  return s;
}

/** The two catalog models of the 2026-12-06 eval, as the picker reads them. */
export const GEMMA: ModelChoice = {
  id: 'gemma',
  label: 'Gemma 4 12B',
  hint: 'Quickest to answer and best at reading charts',
  state: 'loaded',
  stateText: 'Loaded',
  estimateS: 9,
  supportsThinking: true,
  supportsVision: true,
  research: true,
  thinkingFirstAnswerS: 3,
};
export const QWEN: ModelChoice = {
  id: 'qwen',
  label: 'Qwen3.5 9B',
  hint: 'Lighter on the GPU and writes faster once it starts',
  state: 'loadable',
  stateText: 'About 9 s to load',
  estimateS: 9,
  supportsThinking: true,
  supportsVision: true,
  research: false,
  thinkingFirstAnswerS: 25,
};

/** A switch with every field set; override what a case needs. */
export function aSwitch(over: Partial<ModelSwitch> = {}): ModelSwitch {
  return {
    id: 'msw_1',
    reason: 'pick',
    mine: true,
    fromModel: 'gemma',
    fromLabel: 'Gemma 4 12B',
    toModel: 'qwen',
    toLabel: 'Qwen3.5 9B',
    status: 'loading',
    createdAt: T0,
    phaseStartedAt: T0,
    loadStartedAt: T0,
    finishedAt: null,
    estimateS: 9,
    firstLoads: false,
    slow: false,
    queuePosition: null,
    waitS: null,
    waitingForOtherChat: false,
    placement: null,
    errorCode: null,
    error: null,
    notice: null,
    retryAt: null,
    adminHint: null,
    ...over,
  };
}

/** A writable MODEL_PORT with Gemma loaded and both models listed. */
export function fakeModels(over: { models?: ModelChoice[] } = {}) {
  const current = signal<ModelSwitch | null>(null);
  const afterAnswer = signal<Record<string, string>>({});
  const openRequests = signal(0);
  const port = {
    managed: signal(true),
    models: signal<readonly ModelChoice[]>(over.models ?? [GEMMA, QWEN]),
    defaultId: signal<string | null>('gemma'),
    loaded: signal<string | null>('gemma'),
    loadedLabel: signal<string | null>('Gemma 4 12B'),
    placement: signal<'gpu' | 'partial' | 'cpu' | null>('gpu'),
    current,
    othersUsing: signal(false),
    busyMessage: signal<string | null>(null),
    lockToDefault: signal(false),
    thinkingAllowed: signal(true),
    awayLine: signal<string | null>(null),
    afterAnswer,
    openRequests,
    setAfterAnswer: vi.fn((key: string, id: string | null) =>
      afterAnswer.update((m) => {
        const n = { ...m };
        if (id) n[key] = id;
        else delete n[key];
        return n;
      }),
    ),
    requestOpen: vi.fn(() => openRequests.update((n) => n + 1)),
    pick: vi.fn(async () => null),
    cancel: vi.fn(async () => undefined),
    retry: vi.fn(async () => undefined),
    dismiss: vi.fn(() => current.set(null)),
    dismissAway: vi.fn(),
  };
  return port;
}

// The live layer's fields are cast: assistant-events.ts may not list them yet.
const live = (e: Record<string, unknown>) => ev(e as never);

/** The 3.7 order: think, tool, think again, then text. */
export function interleavedScript(): AssistantStreamEvent[] {
  const runId = 'trn_1';
  return [
    ev({
      type: 'RUN_STARTED',
      threadId: 'cnv_1',
      runId,
      input: { userMessageId: 1, kind: 'message' },
    }),
    live({ type: 'STEP_STARTED', stepName: 'model:1', runId }),
    live({ type: 'REASONING_START', messageId: 2, runId, segment: 0 }),
    live({ type: 'REASONING_MESSAGE_START', messageId: 2, runId, segment: 0 }),
    live({
      type: 'CUSTOM',
      name: 'stonks.status',
      runId,
      value: { phase: 'thinking', startedAt: T0 },
    }),
    ev({ type: 'REASONING_MESSAGE_CONTENT', messageId: 2, runId, delta: 'Need prices.' }),
    live({ type: 'REASONING_MESSAGE_END', messageId: 2, runId, segment: 0, durationMs: 1200 }),
    live({ type: 'REASONING_END', messageId: 2, runId, segment: 0, durationMs: 1200 }),
    ev({
      type: 'TOOL_CALL_START',
      toolCallId: 'c1',
      toolCallName: 'get_prices',
      parentMessageId: 2,
      runId,
    }),
    live({
      type: 'CUSTOM',
      name: 'stonks.tool_meta',
      runId,
      value: {
        toolCallId: 'c1',
        tool: 'get_prices',
        label: 'Prices',
        badge: 'reads',
        status: 'running',
        startedAt: T0 + 50,
        argsSummary: 'AAPL.US, MSFT.US · 1y daily',
      },
    }),
    live({
      type: 'CUSTOM',
      name: 'stonks.tool_progress',
      runId,
      value: { toolCallId: 'c1', message: 'Reading bars', pct: 40 },
    }),
    live({
      type: 'CUSTOM',
      name: 'stonks.tool_meta',
      runId,
      value: {
        toolCallId: 'c1',
        tool: 'get_prices',
        label: 'Prices',
        badge: 'reads',
        status: 'done',
        durationMs: 640,
        resultSummary: '504 rows',
      },
    }),
    live({ type: 'STEP_STARTED', stepName: 'model:2', runId }),
    live({ type: 'REASONING_START', messageId: 3, runId, segment: 1 }),
    ev({ type: 'REASONING_MESSAGE_CONTENT', messageId: 3, runId, delta: 'MSFT leads.' }),
    live({ type: 'REASONING_END', messageId: 3, runId, segment: 1, durationMs: 800 }),
    live({
      type: 'CUSTOM',
      name: 'stonks.status',
      runId,
      value: { phase: 'writing', startedAt: T0 },
    }),
    ev({ type: 'TEXT_MESSAGE_START', messageId: 3, role: 'assistant', runId }),
    ev({ type: 'TEXT_MESSAGE_CONTENT', messageId: 3, delta: 'MSFT did better.', runId }),
    ev({ type: 'TEXT_MESSAGE_END', messageId: 3, runId }),
    live({
      type: 'CUSTOM',
      name: 'stonks.usage',
      runId,
      value: {
        runId,
        completionTokens: 2100,
        tokensPerSecond: 38,
        elapsedMs: 60_000,
        estimated: false,
      },
    }),
    live({
      type: 'RUN_FINISHED',
      threadId: 'cnv_1',
      runId,
      outcome: 'success',
      result: { ending: 'answered', assistantMessageId: 3 },
      usage: { completionTokens: 2100, tokensPerSecond: 38, elapsedMs: 63_000, modelCalls: 2 },
    }),
  ];
}
