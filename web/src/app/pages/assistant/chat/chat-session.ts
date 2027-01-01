import {
  DestroyRef,
  Injectable,
  InjectionToken,
  computed,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';

import type {
  AssistantStreamEvent,
  ChatMode,
  Interrupt,
  QueueItem,
} from '../../../api/assistant-events';
import { AssistantChatService } from '../../../api/assistant-chat.service';
import { AssistantKeysService } from '../../../api/assistant-keys.service';
import {
  ASSISTANT_STREAM,
  type StreamFailure,
  type StreamHandle,
} from '../../../api/assistant-stream';
import type { ConversationDetailView, WhileAwayView } from '../../../api/generated/types.gen';
import { ApiError } from '../../../core/http/api-error';
import {
  ANNOUNCER,
  ATTACHMENTS_PORT,
  type AttachmentRef,
  MODEL_PORT,
  OPEN_PHASES,
  SESSION_PORT,
} from '../contracts';
import { announcementFor } from './announcer';
import {
  type ChatMessage,
  type ChatState,
  type ContextRefChip,
  type DetailLike,
  type LocalSendState,
  addLocalQueueItem,
  addLocalUser,
  fromDetail,
  initialState,
  markUndone,
  prependPage,
  reduce,
  removeLocal,
  setLocal,
  settleQueueItem,
  startSentRun,
  stampAnswerModel,
  withUnsentRows,
} from './chat-state';
import { COPY } from './copy';
import { ORDER_POLL_MS, orderStatusEvents, watchedDraftIds } from './order-status-watch';
import { COPY as KEYS_COPY } from '../shell/copy';
import { FrameBatcher, type FrameScheduler, animationFrame } from './frame-batcher';
import { quoteBlock } from './ask-about';
import { t } from '../../../core/i18n/translate';
import { jsonCodec, readStored, writeStored } from '../../../core/storage/stored';
import { ToastService } from '../../../core/notify/toast.service';
import { DraftStore } from './draft-store';

/** Frame scheduler for the event batcher (tests pass a synchronous one). */
export const CHAT_FRAME_SCHEDULER = new InjectionToken<FrameScheduler>('CHAT_FRAME_SCHEDULER', {
  providedIn: 'root',
  factory: () => animationFrame,
});

/** Reconnect delays (spec 9.2). */
export const BACKOFF_MS = [1000, 2000, 4000, 8000, 15000];
/** Every REST call is bounded so a stuck server never freezes the chat. */
export const CALL_TIMEOUT_MS = 15_000;
/** Offline holds last 5 minutes (CHAT-CONV-24). */
export const OFFLINE_HOLD_MS = 5 * 60_000;
export const PAGE_SIZE = 40;
/**
 * P49: while a run shows and no stream event came for this long, read the stored
 * chat, then again with backoff, so a finished or failed reply shows even when
 * the stream is lost (CHAT-STREAM-4, incident 2026-12-08 21:03).
 */
export const STALL_REFETCH_MS = [5000, 10_000, 20_000, 30_000];
/** No frame (heartbeats included) this long while a run is set: the line says it checks the server (spec 4.6). */
export const QUIET_MS = 20_000;
/** No frame this long: the stream is dead, close it and reconnect (spec 4.6). */
export const DEAD_MS = 35_000;
/** The quiet check's read of the stored chat is bounded this tightly. */
export const QUIET_CHECK_MS = 5000;
/** A delta in the last this many ms makes the mark pulse and the caret blink (spec 4.3, F11). */
export const FRESH_DELTA_MS = 2000;
/** A seen chat is told to the server at most this often while you read it (CHAT-FAIL-25). */
export const SEEN_DEBOUNCE_MS = 1000;
/** A clean server close reconnects after this long, with no "Reconnecting" said. */
export const CLOSED_RETRY_MS = 500;
/** For reads that correct the open chat: never a copy kept for reading offline. */
const FRESH = { fresh: true };
/** A hidden tab with nothing running or waiting lets its stream go after this long. */
export const HIDDEN_REST_MS = 10_000;

export function withTimeout<T>(p: Promise<T>, ms = CALL_TIMEOUT_MS): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(
      () => reject(new ApiError(0, 'Timeout', t('The server did not answer in time. Try again.'))),
      ms,
    );
    p.then(
      (v) => {
        clearTimeout(timer);
        resolve(v);
      },
      (e) => {
        clearTimeout(timer);
        reject(e);
      },
    );
  });
}

export function newClientId(): string {
  try {
    return globalThis.crypto.randomUUID();
  } catch {
    return `c${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
  }
}

export interface Outgoing {
  text: string;
  attachmentIds: readonly string[];
  contextRefs: readonly ContextRefChip[];
  /** Edit of a sent message: it reruns from that point as a new branch (CHAT-QUEUE-6). */
  editOf?: number | null;
  /** `steer`: join the running answer at its next step instead of queueing (spec 3.5). */
  deliver?: 'queue' | 'steer';
  parentId?: number | null;
  withdrawDraftIds?: readonly string[];
}

/** Text a session hands back to the composer (queue Escape, a held message that gave up). */
export interface Returned {
  text: string;
  attachmentIds: string[];
  /** A quoted block from "Ask about this" (CHAT-CONV-18): it goes above what you typed. */
  quote?: boolean;
  /** A follow-up chip (CHAT-CONV-17): it goes after what you typed. */
  suggestion?: boolean;
}

/** What a new chat is made with: what its composer showed. */
interface NewChat {
  thinking: boolean;
  model: string | null;
  mode: ChatMode;
  temporary: boolean;
}

/**
 * One chat. The session shows one at a time, so everything that waits or
 * answers later carries the chat it is for, and never uses the one open then.
 */
interface Chat {
  /** Null until a new chat is stored. */
  id: string | null;
  readonly draftKey: string;
  /** For a new chat that is not on screen any more. */
  settings: NewChat | null;
}

/** The composer (its text and files) a chat uses: the page names it the same way. */
const composerKey = (chat: Chat) => chat.id ?? chat.draftKey;

/** Those settings as the composer reads them. */
const asSet = ({ thinking, model, mode }: NewChat) => ({
  thinking,
  model,
  mode,
  askBeforeChange: mode === 'ask',
});

interface Pending {
  clientMessageId: string;
  out: Outgoing;
  heldAt: number;
  kind: 'uploads' | 'offline' | 'model';
  chat: Chat;
  /** The composer its files upload in. */
  filesKey: string;
  /** The model it waits for, by name. */
  heldFor?: string;
}

const HELD_AS = {
  uploads: 'held_uploads',
  offline: 'held_offline',
  model: 'held_model',
} as const satisfies Record<Pending['kind'], LocalSendState>;

/** Messages that wait, as this tab keeps them over a reload (CHAT-CONV-24). */
const HELD = jsonCodec<readonly Pending[]>((v) =>
  Array.isArray(v) ? v.filter(isPending) : undefined,
);

function isPending(v: unknown): v is Pending {
  const p = v as Partial<Pending> | null;
  return (
    typeof p?.clientMessageId === 'string' &&
    typeof p.heldAt === 'number' &&
    typeof p.kind === 'string' &&
    p.kind in HELD_AS &&
    typeof p.out?.text === 'string' &&
    Array.isArray(p.out.attachmentIds) &&
    Array.isArray(p.out.contextRefs) &&
    typeof p.chat?.draftKey === 'string' &&
    (typeof p.chat.id === 'string' || (p.chat.id === null && !!p.chat.settings))
  );
}

/** The return lines of an opened chat, or null when nothing happened (CHAT-FAIL-25). */
function awayOf(detail: ConversationDetailView): WhileAwayView | null {
  const away = detail.whileAway;
  return away?.items?.length ? away : null;
}

function isUnauthorized(e: unknown): boolean {
  return e instanceof ApiError && e.status === 401;
}

export type Connection = 'idle' | 'connecting' | 'open' | 'reconnecting' | 'failed';

/**
 * One open conversation (spec 9.2). It reads the event stream, keeps lastSeq
 * and reconnects with backoff, on visibility, on `online` and after sign-in
 * (CHAT-FAIL-4, CHAT-FAIL-26). Closing the view closes the stream but never
 * stops a turn: only `stop()` does (spec D3).
 */
@Injectable()
export class ChatSession {
  private readonly api = inject(AssistantChatService);
  private readonly stream = inject(ASSISTANT_STREAM);
  private readonly attachments = inject(ATTACHMENTS_PORT);
  private readonly sessionPort = inject(SESSION_PORT);
  private readonly announcer = inject(ANNOUNCER);
  private readonly schedule = inject(CHAT_FRAME_SCHEDULER);
  private readonly model = inject(MODEL_PORT);
  private readonly drafts = inject(DraftStore);
  private readonly toasts = inject(ToastService);

  private readonly _state = signal<ChatState>(initialState(null));
  readonly state = this._state.asReadonly();
  readonly connection = signal<Connection>('idle');
  readonly loadError = signal<string | null>(null);
  readonly olderError = signal<string | null>(null);
  readonly loadingOlder = signal(false);
  readonly hasMore = signal(false);
  readonly loading = signal(false);
  /** Set when a new chat was stored on its first send (CHAT-CONV-20). */
  readonly created = signal<string | null>(null);
  /** Set when a new chat was stored after you had opened another one: the list shows it. */
  readonly stored = signal<string | null>(null);
  readonly title = signal<string | null>(null);
  /** The chat this one was branched from (CHAT-QUEUE-10). */
  readonly source = signal<{ conversationId: string; messageId: number | null } | null>(null);
  /**
   * Messages of every chat that wait for their uploads, the connection or the
   * model (CHAT-FAIL-27, CHAT-CONV-24, CHAT-MODEL-8).
   */
  readonly pending = signal<readonly Pending[]>([]);
  /** Text handed back to the composer; the view consumes and clears it. */
  readonly returned = signal<Returned | null>(null);
  /** The last stop was asked from the composer (focus stays) or elsewhere (focus to Retry). */
  readonly lastStopFrom = signal<'composer' | 'elsewhere' | null>(null);
  /** The answer a stop was asked for, so focus lands inside it (CHAT-A11Y-4). */
  readonly lastStopKey = signal<string | null>(null);
  /** Stop was pressed and the turn has not ended yet (CHAT-QUEUE-4). */
  readonly stopping = signal(false);
  /** Why the last stop failed; cleared by the next press (CHAT-CONV-3). */
  readonly stopError = signal<string | null>(null);
  /** An edit that could not be sent, reopened in place with its text (CHAT-CONV-19). */
  readonly reopenEdit = signal<{ messageId: number; text: string } | null>(null);
  /** What happened while you were away, shown where you left the chat (CHAT-FAIL-25). */
  readonly away = signal<WhileAwayView | null>(null);
  private seenTimer: ReturnType<typeof setTimeout> | null = null;

  // ---- live (transcript)
  /** No frame for QUIET_MS while a run is set: the line adds "Checking the server" (C-LIVE-3). */
  readonly quiet = signal(false);
  /** Device time of the last text or reasoning delta (pulse and caret, spec 4.3). */
  readonly lastDeltaAt = signal(0);
  /** Device time of the last frame of any kind, heartbeats included. */
  lastFrameAt = 0;
  private quietTimer: ReturnType<typeof setTimeout> | null = null;
  private deadTimer: ReturnType<typeof setTimeout> | null = null;
  private quietCheck: Promise<void> | null = null;
  /** Runs whose replay from startSeq the server could not serve (buffer expired). */
  private readonly noReplay = new Set<string>();
  // ---- keys (composer)
  private readonly keysApi = inject(AssistantKeysService);
  /**
   * What the assistant may do in this chat (spec 5.5). The server's `mode`
   * wins; an older chat maps from Ask before changes. A new chat starts in Ask.
   */
  readonly mode = computed<ChatMode>(() => {
    const c = this._state().conversation;
    if (c.mode) return c.mode;
    return c.askBeforeChange === false ? 'auto' : 'ask';
  });

  readonly messages = computed(() => this._state().messages);
  readonly isRunning = computed(() => this._state().run !== null);
  /**
   * The running turn's id once its answer exists. A send starts the run before
   * RUN_STARTED adds the answer (CHAT-STREAM-4), so keying on the run alone
   * would stamp nothing and never run again for that turn (CHAT-MODEL-10).
   */
  private readonly runId = computed(() => this._state().run?.runId ?? null);
  /** The chat's model when the running turn started (CHAT-MODEL-10). */
  private runModel: { runId: string; model: string | null } | null = null;
  private readonly answerRunId = computed(() => {
    const s = this._state();
    const run = s.run;
    if (!run) return null;
    const has = s.messages.some(
      (m) => m.key === run.answerKey || (m.role === 'assistant' && m.runId === run.runId),
    );
    return has ? run.runId : null;
  });
  /** The model this chat answers on: its pick, else the default; an admin lock wins (CHAT-MODEL-38). */
  readonly modelId = computed(() => {
    const def = this.model.defaultId();
    if (this.model.lockToDefault()) return def;
    const picked = this._state().conversation.model ?? null;
    return picked && this.model.models().some((m) => m.id === picked) ? picked : def;
  });
  /** A switch that loads this chat's model is running: sends wait for it (CHAT-MODEL-8). */
  readonly switchingToMine = computed(() => {
    const sw = this.model.current();
    return !!sw && OPEN_PHASES.includes(sw.status) && sw.toModel === this.modelId() ? sw : null;
  });
  readonly status = computed(() => this._state().status);
  readonly queue = computed(() => this._state().queue);
  readonly interrupts = computed(() => this._state().interrupts);
  readonly versions = computed(() => this._state().versions);
  readonly contextPct = computed(
    () => this._state().usage?.contextPct ?? this._state().status?.contextPct ?? null,
  );
  readonly usage = computed(() => this._state().usage);
  readonly plan = computed(() => this._state().plan);
  readonly activeToolCalls = computed(() =>
    Object.values(this._state().tools).filter(
      (t) => t.meta?.status === 'running' || (t.endedAt === null && t.result === null),
    ),
  );
  readonly pendingInterrupt = computed<Interrupt | null>(() => this._state().interrupts[0] ?? null);

  private chat: Chat = { id: null, draftKey: 'new', settings: null };
  private get conversationId(): string | null {
    return this.chat.id;
  }
  private get draftKey(): string {
    return composerKey(this.chat);
  }
  private handle: StreamHandle | null = null;
  private attempt = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private readonly batcher = new FrameBatcher<AssistantStreamEvent>(
    (events) => this.apply(events),
    (cb) => this.schedule(cb),
  );
  private disposed = false;
  private readonly listeners: (() => void)[] = [];
  private offlineTimers = new Map<string, ReturnType<typeof setTimeout>>();
  private uploadWatch: ReturnType<typeof setInterval> | null = null;
  private stopTimer: ReturnType<typeof setTimeout> | null = null;
  private stallTimer: ReturnType<typeof setTimeout> | null = null;
  private stallAttempt = 0;
  private restTimer: ReturnType<typeof setTimeout> | null = null;
  /** Nothing runs, waits in the queue or is on its way. */
  private readonly idle = computed(
    () => !this._state().run && !this.queue().items.length && !this.pending().length,
  );
  private orderPoll: ReturnType<typeof setInterval> | null = null;
  private orderReading = false;

  constructor() {
    const onVisible = () => {
      if (document.visibilityState === 'visible') {
        void this.readAway();
        this.reconnectNow();
      } else {
        this.markSeen(); // you leave here: the return lines start from now (CHAT-FAIL-25)
        this.restWhenHidden();
      }
    };
    const onOnline = () => {
      this.reconnectNow();
      void this.flushOffline();
    };
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVisible);
      this.listeners.push(() => document.removeEventListener('visibilitychange', onVisible));
    }
    if (typeof window !== 'undefined') {
      window.addEventListener('online', onOnline);
      this.listeners.push(() => window.removeEventListener('online', onOnline));
    }
    inject(DestroyRef, { optional: true })?.onDestroy(() => this.dispose());
    // A suggested order's card follows its ticket while the chat is open, whoever
    // decides it and on whichever device (CHAT-GENUI-19).
    effect(() => {
      const live = watchedDraftIds(this._state().orders).length > 0;
      untracked(() => this.watchOrders(live));
    });
    // The live watchdog runs exactly while a run is set (spec 4.6). A send starts
    // the run before any frame, so a stream that never delivers still ends quiet.
    effect(() => {
      const running = this.isRunning();
      untracked(() => {
        if (!running) {
          this.clearWatchdog();
          if (this.quiet()) this.quiet.set(false);
        } else if (!this.quietTimer && !this.deadTimer) {
          this.lastFrameAt = Math.max(this.lastFrameAt, Date.now());
          this.armWatchdog();
        }
      });
    });
    // A hidden tab connects again when something starts here, and rests after it.
    effect(() => {
      const idle = this.idle();
      untracked(() => {
        if (idle) this.restWhenHidden();
        else if (this.connection() === 'idle') this.reconnectNow();
      });
    });
    // A chat you can see is seen up to its last event (CHAT-FAIL-25).
    effect(() => {
      const seq = this._state().lastSeq;
      untracked(() => {
        if (seq >= 0) this.markSeenSoon();
      });
    });
    // Messages held for a model switch go when it is ready, or back to the composer
    // with their attachments when it fails or is cancelled (CHAT-MODEL-8).
    effect(() => {
      const sw = this.model.current();
      const status = sw?.status;
      if (!sw || !status || OPEN_PHASES.includes(status)) return;
      // A pick replaced by a newer one: the held message waits for the newer switch.
      if (sw.errorCode === 'superseded') return;
      untracked(() => this.releaseModelHolds(status === 'ready'));
    });
    // Your pick for this chat failed to load: the chat goes back to the model that is
    // loaded, so the picker never shows a model the next message cannot run on.
    // The server not answering keeps the pick: it retries by itself (CHAT-MODEL-12).
    effect(() => {
      const sw = this.model.current();
      if (!sw || !sw.mine || sw.status !== 'failed' || sw.errorCode === 'unreachable') return;
      if (sw.toModel !== this.modelId()) return;
      untracked(() => void this.revertModel(this.model.loaded() ?? sw.fromModel));
    });
    // Each live answer names the model it ran on (CHAT-MODEL-10): the chat's model and
    // Thinking when the run starts, written on the answer as it streams.
    // The model is read when the run starts, so a pick made before RUN_STARTED
    // adds the answer does not rename it (e2e pick during an answer).
    effect(() => {
      const runId = this.runId();
      if (!runId) return;
      untracked(() => {
        if (this.runModel?.runId !== runId) this.runModel = { runId, model: this.modelId() };
      });
    });
    effect(() => {
      const runId = this.answerRunId();
      if (!runId) return;
      untracked(() => {
        const id = this.runModel?.runId === runId ? this.runModel.model : this.modelId();
        const spec = this.model.models().find((m) => m.id === id);
        if (!spec) return;
        const thinking =
          !!this._state().conversation.thinking &&
          spec.supportsThinking &&
          this.model.thinkingAllowed();
        this._state.update((s) =>
          stampAnswerModel(s, runId, { model: spec.id, modelLabel: spec.label, thinking }),
        );
      });
    });
    this.watchWho();
    // A pick made during an answer starts when the answer ends (CHAT-MODEL-9).
    effect(() => {
      const running = this.isRunning();
      const key = this.conversationId ?? this.draftKey;
      const after = this.model.afterAnswer()[key];
      if (running || !after) return;
      untracked(() => {
        this.model.setAfterAnswer(key, null);
        void this.model.pick(after);
      });
    });
  }

  /** Stonks said who is there only after the chat opened (a start without a network). */
  private watchWho(): void {
    effect(() => {
      if (!this.drafts.heldKey()) return;
      untracked(() => {
        if (!this.opened) return; // `open` takes them up
        this.takeUpHeld();
        this.showHeld();
      });
    });
  }

  private watchOrders(on: boolean): void {
    if (on && !this.orderPoll && !this.disposed) {
      this.orderPoll = setInterval(() => void this.readOrders(), ORDER_POLL_MS);
    } else if (!on && this.orderPoll) {
      clearInterval(this.orderPoll);
      this.orderPoll = null;
    }
  }

  /** One read of the chat's suggested orders; a failed read waits for the next. */
  private async readOrders(): Promise<void> {
    const id = this.conversationId;
    if (!id || this.orderReading) return;
    this.orderReading = true;
    try {
      const fresh = await this.api.suggestedStatuses(id);
      if (this.conversationId !== id) return;
      const events = orderStatusEvents(this._state().orders, fresh, Date.now());
      if (events.length) this._state.update((s) => events.reduce(reduce, s));
    } catch {
      // the stream still pushes decisions; the next read tries again
    } finally {
      this.orderReading = false;
    }
  }

  private releaseModelHolds(ready: boolean): void {
    for (const p of this.pending().filter((x) => x.kind === 'model')) {
      if (ready) void this.sendHeld(p);
      else this.unsend(p);
    }
  }

  /** Server time now (CHAT-FAIL-23). */
  now(): number {
    return Date.now() + this._state().offsetMs;
  }

  // ---- Opening and the stream ------------------------------------------------

  async open(
    conversationId: string | null,
    draftKey: string,
    focusMessageId: number | null = null,
  ): Promise<void> {
    this.closeStream();
    this.opened = true;
    const chat = this.enter(conversationId, draftKey);
    this._state.set(this.freshState(chat));
    this.away.set(null);
    this.loadError.set(null);
    this.hasMore.set(false);
    this.olderError.set(null);
    this.loadingOlder.set(false);
    this.created.set(null);
    this.loading.set(conversationId !== null);
    this.takeUpHeld();
    this.showHeld();
    if (!conversationId) return;
    try {
      const detail = await withTimeout(
        this.api.detail(conversationId, {
          limit: PAGE_SIZE,
          ...(focusMessageId ? { focus_message_id: focusMessageId } : {}),
        }),
      );
      if (this.chat !== chat) return;
      this.applyDetail(detail);
      this.showHeld();
      this.away.set(awayOf(detail));
      this.markSeen();
      this.connect();
    } catch (e) {
      if (this.chat !== chat) return;
      const again = isUnauthorized(e) && (await this.sessionPort.reauthenticate());
      if (this.chat !== chat) return;
      if (again) return this.open(conversationId, draftKey, focusMessageId);
      this.loadError.set(
        e instanceof ApiError ? e.message : t('Cannot load this chat. Try again.'),
      );
    } finally {
      if (this.chat === chat) this.loading.set(false);
    }
  }

  /**
   * Show another chat. It is a new object each time, so an answer that comes
   * late for the last one is told apart from it. Only a new chat that messages
   * still wait for stays the same one, so they all go to one chat.
   */
  private enter(id: string | null, draftKey: string): Chat {
    this.keepSettings(this.chat);
    const waiting = this.pending().find((p) => p.chat.id === null && p.chat.draftKey === draftKey);
    this.chat = (id === null && waiting?.chat) || { id, draftKey, settings: null };
    return this.chat;
  }

  /** An empty screen for `chat`. A new chat you come back to is set as you left it. */
  private freshState(chat: Chat): ChatState {
    const s = initialState(chat.id);
    if (chat.id !== null || !chat.settings) return s;
    return { ...s, conversation: { ...s.conversation, ...asSet(chat.settings) } };
  }

  /** `chat` is the one on screen. */
  private shown(chat: Chat): boolean {
    if (this.disposed) return false;
    return chat === this.chat || (chat.id !== null && chat.id === this.chat.id);
  }

  /** Change what the screen says about `chat`; nothing when another one is open. */
  private change(chat: Chat, update: (s: ChatState) => ChatState): void {
    if (this.shown(chat)) this._state.update(update);
  }

  /** A message was written in this new chat: it is made as it was set then, also after you leave. */
  private keepSettings(chat: Chat): void {
    if (chat.id === null && this.shown(chat)) chat.settings = this.newChatSettings(chat);
  }

  /** What a new chat on screen would be made with. Temporary once is temporary for good. */
  private newChatSettings(chat: Chat): NewChat {
    const { thinking, model } = this._state().conversation;
    return {
      thinking: thinking ?? false,
      model: model ?? null,
      mode: this.createMode ?? this.mode(),
      temporary: this.createTemporary || !!chat.settings?.temporary,
    };
  }

  private applyDetail(detail: ConversationDetailView): void {
    const prev = this._state();
    const next = fromDetail(detail as unknown as DetailLike, prev);
    // Keep optimistic bubbles that the server has not echoed yet.
    const known = new Set(next.messages.map((m) => m.clientMessageId).filter(Boolean));
    const locals = prev.messages.filter((m) => m.local && !known.has(m.clientMessageId));
    const turn = (detail as unknown as DetailLike).runningTurn ?? null;
    // A running turn with its start seq replays from there, so a reload or a
    // second tab shows the partial thinking and text (spec 4.6). Its stored
    // rows so far are rebuilt by the replay, never shown twice.
    const replay =
      !!turn &&
      typeof turn.startSeq === 'number' &&
      turn.startSeq > 0 &&
      !this.noReplay.has(turn.id);
    const messages = replay
      ? next.messages.filter((m) => !(m.role === 'assistant' && m.runId === turn!.id))
      : next.messages;
    // Rows still being sent stay, unless the detail shows they already started.
    const unsent = prev.queue.items.filter((q) => !known.has(q.clientMessageId));
    this._state.set({
      ...next,
      messages: [...messages, ...locals],
      queue: withUnsentRows(next.queue, { ...prev.queue, items: unsent }),
      lastSeq: replay
        ? Math.max(0, Math.min(next.lastSeq, turn!.startSeq! - 1))
        : Math.max(next.lastSeq, 0),
    });
    this.hasMore.set(!!detail.hasMore);
    this.title.set(detail.title ?? null);
    this.source.set(
      detail.sourceConversationId
        ? {
            conversationId: detail.sourceConversationId,
            messageId: detail.sourceMessageId ?? null,
          }
        : null,
    );
    if (turn) {
      // The chat opened after RUN_STARTED went out (a new chat gets its id on
      // first send, a reload, a second tab): the stream resumes after lastSeq,
      // so the running turn comes from the detail. Without it the page showed
      // no status and no Stop, and text for a turn with no stored answer row
      // was dropped (CHAT-FAIL-4, CHAT-STREAM-4).
      this._state.update((s) => {
        if (s.run) return s;
        const users = s.messages.filter((m) => m.role === 'user' && m.id !== null);
        const askedId = (detail.messages as { id: number; role: string; turnId?: string | null }[])
          .filter((m) => m.role === 'user' && m.turnId === turn.id)
          .map((m) => m.id)[0];
        const asker = users.find((m) => m.id === askedId) ?? users[users.length - 1];
        if (!asker || asker.id === null) return s;
        const existing = s.messages.find((m) => m.role === 'assistant' && m.runId === turn.id);
        const startedAt = Date.parse(String(turn.startedAt)) || Date.now();
        return {
          ...s,
          run: {
            runId: turn.id,
            kind: turn.kind,
            startedAt,
            userMessageId: asker.id,
            answerKey: existing?.key ?? `r:${turn.id}`,
          },
          watchedRunId: turn.id,
          // The true phase, never a guessed "Waiting for the model" (F2, F14).
          status: s.status ?? (turn.status as ChatState['status']) ?? null,
          usage: s.usage ?? turn.usage ?? null,
        };
      });
    }
    if (this._state().run) {
      this.watchStall(false);
      this.armWatchdog();
    } else {
      this.clearStall();
      this.clearWatchdog();
    }
  }

  /**
   * The live watchdog (spec 4.6, P49). Any frame re-arms it. QUIET_MS with
   * nothing: the line says it checks the server and the stored chat is read.
   * DEAD_MS with nothing: the stream is closed and opened again.
   */
  private armWatchdog(): void {
    this.clearWatchdog();
    if (this.disposed || !this.conversationId || !this._state().run) return;
    const since = this.lastFrameAt ? Date.now() - this.lastFrameAt : 0;
    this.quietTimer = setTimeout(
      () => {
        this.quietTimer = null;
        this.enterQuiet();
      },
      Math.max(0, QUIET_MS - since),
    );
    this.deadTimer = setTimeout(
      () => {
        this.deadTimer = null;
        this.onDead();
      },
      Math.max(0, DEAD_MS - since),
    );
  }

  private clearWatchdog(): void {
    if (this.quietTimer) clearTimeout(this.quietTimer);
    if (this.deadTimer) clearTimeout(this.deadTimer);
    this.quietTimer = null;
    this.deadTimer = null;
    if (this.quiet() && !this._state().run) this.quiet.set(false);
  }

  /** A frame arrived: the stream is alive. */
  private onFrame(): void {
    this.lastFrameAt = Date.now();
    if (this.quiet()) this.quiet.set(false);
    if (this._state().run) this.armWatchdog();
  }

  private enterQuiet(): void {
    if (this.disposed || !this._state().run || this.quiet()) return;
    this.quiet.set(true);
    this.announcer.announce(COPY['C-LIVE-3']);
    void this.checkQuiet();
  }

  /**
   * Read the stored chat once (bounded, one at a time). A turn that ended
   * shows its stored answer; one still running takes the stored phase and
   * usage and the stream reconnects, replaying what it missed.
   */
  private checkQuiet(): Promise<void> {
    if (this.quietCheck) return this.quietCheck;
    const id = this.conversationId;
    const runId = this._state().run?.runId;
    if (!id || !runId) return Promise.resolve();
    this.quietCheck = (async () => {
      try {
        const detail = await withTimeout(
          this.api.detail(id, { limit: PAGE_SIZE }, FRESH),
          QUIET_CHECK_MS,
        );
        if (this.conversationId !== id || this._state().run?.runId !== runId) return;
        const turn = (detail as unknown as DetailLike).runningTurn ?? null;
        if (!turn || turn.id !== runId) {
          this.applyDetail(detail);
          return;
        }
        this._state.update((s) => ({
          ...s,
          status: (turn.status as ChatState['status']) ?? s.status,
          usage: turn.usage ?? s.usage,
        }));
        this.reconnectNow(true);
      } catch {
        // The dead timer reconnects if nothing comes.
      } finally {
        this.quietCheck = null;
      }
    })();
    return this.quietCheck;
  }

  private onDead(): void {
    if (this.disposed || !this.conversationId || !this._state().run) return;
    this.handle?.close();
    this.handle = null;
    this.connection.set('reconnecting');
    this.announcer.announce(COPY['C-A11Y-13']);
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.retryTimer = null;
    this.attempt = Math.max(this.attempt, 1);
    this.connect();
    this.lastFrameAt = Date.now();
    this.armWatchdog();
  }

  /**
   * P49 stall watch: (re)arm the timer that reads the stored chat when no stream
   * event came for a while. `fresh` means something just arrived: start over.
   */
  private watchStall(fresh: boolean): void {
    if (fresh) this.stallAttempt = 0;
    if (this.stallTimer) {
      if (!fresh) return;
      clearTimeout(this.stallTimer);
      this.stallTimer = null;
    }
    if (this.disposed || !this.conversationId || !this._state().run) return;
    const delay = STALL_REFETCH_MS[Math.min(this.stallAttempt, STALL_REFETCH_MS.length - 1)];
    this.stallTimer = setTimeout(() => {
      this.stallTimer = null;
      if (this.disposed || !this._state().run) return;
      this.stallAttempt++;
      void this.refetchIfTurnEnded().finally(() => this.watchStall(false));
    }, delay);
  }

  private clearStall(): void {
    if (this.stallTimer) clearTimeout(this.stallTimer);
    this.stallTimer = null;
    this.stallAttempt = 0;
  }

  /**
   * A browser opens only 6 connections to one host, so chats left open in
   * other tabs would starve the one in use. A hidden tab with nothing running
   * or waiting closes its stream after a moment. Shown again it takes up where
   * it left (`reconnectNow`), and nothing is lost: the server replays the rest.
   */
  private restWhenHidden(): void {
    if (this.restTimer) clearTimeout(this.restTimer);
    this.restTimer = null;
    if (!this.mayRest()) return;
    this.restTimer = setTimeout(() => {
      this.restTimer = null;
      if (this.mayRest()) this.closeStream();
    }, HIDDEN_REST_MS);
  }

  private mayRest(): boolean {
    return document.visibilityState === 'hidden' && !!this.handle && this.idle();
  }

  private connect(): void {
    const id = this.conversationId;
    if (!id || this.disposed) return;
    this.connection.set(this.attempt === 0 ? 'connecting' : 'reconnecting');
    this.handle = this.stream.open(id, this._state().lastSeq, {
      open: () => {
        if (this.attempt > 0) this.announcer.announce(COPY['C-A11Y-14']);
        this.attempt = 0;
        this.connection.set('open');
      },
      frame: () => this.onFrame(),
      event: (e) => {
        this.onFrame();
        this.batcher.push(e);
      },
      ended: (failure) => this.onEnded(failure),
    });
    this.restWhenHidden();
  }

  private onEnded(failure: StreamFailure | null): void {
    this.batcher.flush();
    this.handle = null;
    if (this.disposed || !this.conversationId) return;
    if (failure === 'not_found') {
      this.connection.set('failed');
      return;
    }
    if (failure === 'unauthorized') {
      this.connection.set('reconnecting');
      void this.sessionPort.reauthenticate().then((ok) => {
        if (ok) this.reconnectNow();
        else this.connection.set('failed');
      });
      return;
    }
    // A stream that ends while a turn runs may have lost that turn's events (a
    // buffering proxy, a phone that slept). Read the stored state now, so a
    // reply that is already saved shows without a reload (CHAT-STREAM-4,
    // incident 2026-12-08); the reconnect below then resumes after lastSeq.
    if (this._state().run) void this.refetchIfTurnEnded();
    if (failure === 'closed') {
      // A clean close is not a failure: open again quietly (spec 4.6).
      this.connection.set('connecting');
      if (this.retryTimer) clearTimeout(this.retryTimer);
      this.retryTimer = setTimeout(() => {
        this.retryTimer = null;
        this.connect();
      }, CLOSED_RETRY_MS);
      return;
    }
    if (this.attempt === 0) this.announcer.announce(COPY['C-A11Y-13']);
    const delay = BACKOFF_MS[Math.min(this.attempt, BACKOFF_MS.length - 1)];
    this.attempt++;
    this.connection.set('reconnecting');
    this.retryTimer = setTimeout(() => {
      this.retryTimer = null;
      this.connect();
    }, delay);
  }

  /**
   * Reattach at once (visible tab, back online, signed in again). An open
   * stream that has said nothing for QUIET_MS is treated as gone (spec 4.6).
   */
  reconnectNow(force = false): void {
    if (!this.conversationId || this.disposed) return;
    const fresh = !this.lastFrameAt || Date.now() - this.lastFrameAt < QUIET_MS;
    if (!force && this.connection() === 'open' && fresh) return;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.retryTimer = null;
    this.handle?.close();
    this.handle = null;
    this.connect();
  }

  private closeStream(): void {
    this.batcher.flush();
    this.clearStall();
    this.clearWatchdog();
    this.quiet.set(false);
    this.lastFrameAt = 0;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.retryTimer = null;
    this.handle?.close();
    this.handle = null;
    this.attempt = 0;
    this.connection.set('idle');
  }

  private apply(events: readonly AssistantStreamEvent[]): void {
    let s = this._state();
    let delta = false;
    for (const e of events) {
      const before = s;
      s = reduce(s, e);
      if (e.type === 'TEXT_MESSAGE_CONTENT' || e.type === 'REASONING_MESSAGE_CONTENT') delta = true;
      if (s !== before) {
        const text = announcementFor(e, before, s);
        // A stop pressed here was said already; the ack says it for a stop from elsewhere.
        const said = text === COPY['C-STAT-14'] && this.stopping();
        if (text && !said) this.announcer.announce(text);
      }
      // The server could not replay this run from its start: never ask again.
      if (s.reset === 'buffer_expired' && s.run) this.noReplay.add(s.run.runId);
    }
    this._state.set(s);
    if (delta) this.lastDeltaAt.set(Date.now());
    // Any event, a heartbeat included, shows the stream is alive (P49).
    if (s.run) this.watchStall(true);
    else {
      this.clearStall();
      this.clearWatchdog();
      if (this.quiet()) this.quiet.set(false);
    }
    if (!s.run || s.run.runId !== this.stoppingRun) this.clearStopping();
    if (s.reset) void this.refetch();
    else if (s.needsRefetch && !s.run) void this.refetch();
    if (s.conversation.title) this.title.set(s.conversation.title);
  }

  /** Apply queued events now (tests, end of stream). */
  flush(): void {
    this.batcher.flush();
  }

  async refetch(): Promise<void> {
    const id = this.conversationId;
    if (!id) return;
    this._state.update((s) => ({ ...s, reset: null, needsRefetch: false }));
    try {
      const detail = await withTimeout(this.api.detail(id, { limit: PAGE_SIZE }, FRESH));
      if (this.conversationId === id) this.applyDetail(detail);
    } catch {
      // The live state stays; the next event or reconnect tries again.
    }
  }

  /**
   * After a stream ends mid-turn: apply the stored detail only when the turn
   * has ended on the server. While it still runs the live state (with text
   * streamed so far) stays and the reconnect replays what was missed.
   */
  private async refetchIfTurnEnded(): Promise<void> {
    const id = this.conversationId;
    const runId = this._state().run?.runId;
    if (!id || !runId) return;
    try {
      const detail = await withTimeout(this.api.detail(id, { limit: PAGE_SIZE }, FRESH));
      if (this.conversationId !== id || this._state().run?.runId !== runId) return;
      if (detail.runningTurn?.id === runId) return;
      this.applyDetail(detail);
    } catch {
      // The reconnect tries again.
    }
  }

  /** Older messages for the top loader (CHAT-STATE-5). */
  async loadOlder(): Promise<void> {
    const chat = this.chat;
    const id = chat.id;
    const first = this._state().messages.find((m) => m.id !== null);
    if (!id || !first?.id || this.loadingOlder()) return;
    this.loadingOlder.set(true);
    this.olderError.set(null);
    try {
      const detail = await withTimeout(
        this.api.detail(id, { before_id: first.id, limit: PAGE_SIZE }),
      );
      if (this.chat !== chat) return;
      const older = fromDetail(detail as unknown as DetailLike);
      this._state.update((s) => prependPage(s, older));
      this.hasMore.set(!!detail.hasMore);
    } catch (e) {
      if (this.chat !== chat) return;
      this.olderError.set(
        e instanceof ApiError ? e.message : t('Cannot load older messages. Try again.'),
      );
    } finally {
      if (this.chat === chat) this.loadingOlder.set(false);
    }
  }

  // ---- Sending -----------------------------------------------------------------

  /**
   * Send a message. The bubble shows at once (CHAT-CONV-19); while a turn runs
   * it joins the queue instead (CHAT-QUEUE-1). Uploads still running hold it
   * (CHAT-FAIL-27); offline holds it for 5 minutes (CHAT-CONV-24). It goes to
   * the chat it was written in, whichever one is open by then.
   */
  async send(out: Outgoing, clientMessageId = newClientId()): Promise<void> {
    this.dismissAway();
    if (this.switchingToMine() && !this.isRunning()) {
      this.hold(clientMessageId, out, 'model');
      return;
    }
    if (this.attachments.pendingCount(this.draftKey)() > 0) {
      this.hold(clientMessageId, out, 'uploads');
      return;
    }
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      this.hold(clientMessageId, out, 'offline');
      return;
    }
    await this.post(this.chat, clientMessageId, out);
  }

  /**
   * Send now (Ctrl+Enter while a turn runs, spec 5.3): the message, and every
   * queued row, join the running answer at its next step (`deliver: steer`).
   * With nothing running it is a plain send.
   */
  async sendNow(out: Outgoing, clientMessageId = newClientId()): Promise<void> {
    if (!this.isRunning()) return this.send(out, clientMessageId);
    this.announcer.announce(KEYS_COPY['C-KEY-7']);
    await this.post(this.chat, clientMessageId, { ...out, deliver: 'steer' });
  }

  private hold(clientMessageId: string, out: Outgoing, kind: Pending['kind']): void {
    const chat = this.chat;
    this.keepSettings(chat);
    const p: Pending = {
      clientMessageId,
      out,
      heldAt: Date.now(),
      kind,
      chat,
      filesKey: this.draftKey,
      heldFor: kind === 'model' ? this.switchingToMine()?.toLabel : undefined,
    };
    this.pending.update((list) => [...list, p]);
    this.showHeld();
    this.keepHeld();
    if (kind === 'offline') {
      this.announcer.announce(COPY['C-A11Y-15']);
      this.watchOffline(p);
    } else if (kind === 'uploads') {
      this.watchUploads();
    }
  }

  /** The waiting messages of the chat on screen, each as a bubble with Cancel. */
  private showHeld(): void {
    for (const p of this.pending()) {
      this.change(p.chat, (s) =>
        addLocalUser(s, {
          clientMessageId: p.clientMessageId,
          text: p.out.text,
          attachmentIds: [...p.out.attachmentIds],
          contextRefs: [...p.out.contextRefs],
          at: p.heldAt + s.offsetMs,
          local: HELD_AS[p.kind],
          parentId: p.out.parentId ?? null,
          replaceFromId: p.out.editOf ?? null,
          heldFor: p.heldFor,
        }),
      );
    }
  }

  private watchUploads(): void {
    if (this.uploadWatch) return;
    this.uploadWatch = setInterval(() => {
      const held = this.pending().filter((p) => p.kind === 'uploads');
      for (const key of new Set(held.map((p) => p.filesKey))) {
        if (this.attachments.pendingCount(key)() > 0) continue;
        const ids = this.attachments.takeReady(key);
        for (const p of held.filter((x) => x.filesKey === key)) void this.sendHeld(p, ids);
      }
      if (this.pending().some((p) => p.kind === 'uploads')) return;
      clearInterval(this.uploadWatch!);
      this.uploadWatch = null;
    }, 200);
  }

  private watchOffline(p: Pending): void {
    this.offlineTimers.set(
      p.clientMessageId,
      setTimeout(() => this.giveUpOffline(p), Math.max(0, p.heldAt + OFFLINE_HOLD_MS - Date.now())),
    );
  }

  /** The wait is over: send it to its own chat, once. */
  private async sendHeld(p: Pending, files: readonly string[] = []): Promise<void> {
    if (this.disposed || !this.pending().includes(p)) return;
    this.dropPending(p);
    const attachmentIds = [...p.out.attachmentIds, ...files];
    return this.post(p.chat, p.clientMessageId, { ...p.out, attachmentIds });
  }

  /** It will not be sent: its text and chips go back to the composer of its chat. */
  private unsend(p: Pending): void {
    this.dropPending(p);
    this.change(p.chat, (s) => removeLocal(s, p.clientMessageId));
    this.giveBack(p.chat, { text: p.out.text, attachmentIds: [...p.out.attachmentIds] });
  }

  /** Cancel a held message: its text and chips go back to the composer. */
  cancelHeld(clientMessageId: string): void {
    const p = this.pending().find((x) => x.clientMessageId === clientMessageId);
    if (p) this.unsend(p);
  }

  private dropPending(p: Pending): void {
    this.pending.update((list) => list.filter((x) => x.clientMessageId !== p.clientMessageId));
    clearTimeout(this.offlineTimers.get(p.clientMessageId));
    this.offlineTimers.delete(p.clientMessageId);
    this.keepHeld();
  }

  private giveUpOffline(p: Pending): void {
    if (!this.pending().includes(p)) return;
    this.unsend(p);
    this.announcer.announce(COPY['C-STAT-12']);
  }

  /** Send offline holds once with their ids when the connection returns. */
  async flushOffline(): Promise<void> {
    for (const p of this.pending().filter((x) => x.kind === 'offline')) {
      if (Date.now() - p.heldAt > OFFLINE_HOLD_MS) this.giveUpOffline(p);
      else await this.sendHeld(p);
    }
  }

  /** Keep the waiting messages in this tab. Storage full or blocked: they still wait here. */
  private keepHeld(): void {
    const key = this.drafts.heldKey();
    const held = this.pending();
    if (key) writeStored(key, held.length ? held : null, HELD, 'session');
  }

  /** A chat was opened: before that, kept messages wait for it. */
  private opened = false;
  /** Whose kept messages were read already. */
  private heldFrom: string | null = null;

  /**
   * Take up the messages this tab kept when the page went away or loaded
   * again, once (CHAT-CONV-24). One held offline waits on, or goes now. One
   * that waited for the model or its files is unsent text again.
   */
  private takeUpHeld(): void {
    const key = this.drafts.heldKey();
    if (!key || key === this.heldFrom) return;
    this.heldFrom = key;
    const known = new Set(this.pending().map((p) => p.clientMessageId));
    // Messages of one new chat share it again, so it is made once.
    const chats = new Map<string, Chat>();
    if (this.chat.id === null) chats.set(this.chat.draftKey, this.chat);
    const kept = readStored(key, HELD, [], 'session')
      .filter((p) => !known.has(p.clientMessageId))
      .map((p): Pending => {
        const at = composerKey(p.chat);
        const chat = chats.get(at) ?? p.chat;
        chats.set(at, chat);
        if (chat.id === null && !chat.settings) {
          const settings = p.chat.settings!;
          chat.settings = settings;
          this.change(chat, (s) => ({
            ...s,
            conversation: { ...s.conversation, ...asSet(settings) },
          }));
        }
        return { ...p, chat };
      });
    this.pending.update((list) => [...kept, ...list]);
    this.keepHeld();
    for (const p of kept) {
      if (p.kind === 'offline') this.watchOffline(p);
      else this.unsend(p);
    }
    if (typeof navigator === 'undefined' || navigator.onLine) void this.flushOffline();
  }

  /** Include again: earlier images go back in this chat's composer (CHAT-ATT-12). */
  includeAgain(refs: readonly AttachmentRef[]): void {
    if (!refs.length) return;
    this.attachments.restore(
      this.draftKey,
      refs.map((r) => r.id),
      refs,
    );
  }

  /** "Ask about this" (CHAT-CONV-18): the selection as a quote in the composer, never sent. */
  quote(selection: string): void {
    const q = quoteBlock(selection);
    if (!q) return;
    const prev = this.returned();
    this.returned.set(
      prev
        ? { ...prev, text: [q, prev.text].filter(Boolean).join('\n\n') }
        : { text: q, attachmentIds: [], quote: true },
    );
  }

  /** A follow-up chip (CHAT-CONV-17): its text goes in the composer and is never sent. */
  suggest(text: string): void {
    const clean = text.trim();
    if (!clean) return;
    const prev = this.returned();
    this.returned.set(
      prev
        ? { ...prev, text: [prev.text, clean].filter(Boolean).join('\n\n') }
        : { text: clean, attachmentIds: [], suggestion: true },
    );
  }

  /**
   * Text back in the composer of `chat`. While another chat is open it goes to
   * the kept draft there, and a toast says so: nothing on screen would.
   */
  private giveBack(chat: Chat, r: Returned): void {
    const key = composerKey(chat);
    if (!this.shown(chat)) {
      this.drafts.giveBack(key, r);
      this.toasts.info(COPY['C-STAT-not-sent-elsewhere']);
      return;
    }
    const prev = this.returned();
    if (r.attachmentIds.length) this.attachments.restore(key, r.attachmentIds);
    this.returned.set(
      prev
        ? {
            text: [prev.text, r.text].filter(Boolean).join('\n\n'),
            attachmentIds: [...prev.attachmentIds, ...r.attachmentIds],
          }
        : r,
    );
  }

  /** The id of `chat`, stored on its first message (CHAT-CONV-20). */
  private async ensureConversation(chat: Chat): Promise<string> {
    if (chat.id) return chat.id;
    // The chat starts in the mode its pill shows (spec 5.5: Ask before
    // changes). A mode the server does not open to this person (a viewer, a
    // halt) is refused with 409; the chat is then made with the server's own.
    const own = (!this.shown(chat) && chat.settings) || this.newChatSettings(chat);
    const rest = {
      thinking: own.thinking,
      ...(own.model ? { model: own.model } : {}),
      ...(own.temporary ? { temporary: true } : {}),
    };
    const created = await withTimeout(this.api.create({ ...rest, mode: own.mode })).catch(
      (e: unknown) => {
        if (e instanceof ApiError && e.status === 409) return withTimeout(this.api.create(rest));
        throw e;
      },
    );
    chat.id = created.id;
    this.keepHeld(); // Its other waiting messages go to this chat, also after a reload.
    if (!this.shown(chat)) {
      // You opened another chat meanwhile: this one joins the list and you stay.
      this.stored.set(created.id);
      return created.id;
    }
    this._state.update((s) => ({
      ...s,
      conversationId: created.id,
      queue: { ...s.queue, conversationId: created.id },
    }));
    this.created.set(created.id);
    this.connect();
    // A mode picked before the first message is saved on the new chat.
    if (this.mode() !== 'ask') void this.saveMode(created.id, this.mode(), 'ask');
    return created.id;
  }

  /** Queued sends whose POST has not answered yet, by client message id. */
  private readonly inflight = new Map<string, Promise<void>>();
  /** Rows being handed back by queue Escape: the server's echo must not show them again. */
  private readonly returning = new Set<string>();

  private post(chat: Chat, clientMessageId: string, out: Outgoing): Promise<void> {
    this.keepSettings(chat);
    const queued = this.shown(chat) && this.isRunning() && out.editOf == null;
    const done = this.postNow(chat, clientMessageId, out, queued);
    if (queued) {
      this.inflight.set(clientMessageId, done);
      void done.finally(() => this.inflight.delete(clientMessageId));
    }
    return done;
  }

  /** The last send in flight; the next one waits for it (CHAT-QUEUE-1). */
  private sendOrder: Promise<void> = Promise.resolve();

  private async postNow(
    chat: Chat,
    clientMessageId: string,
    out: Outgoing,
    queued: boolean,
  ): Promise<void> {
    if (queued) {
      this.change(chat, (s) =>
        addLocalQueueItem(s, {
          id: `local:${clientMessageId}`,
          clientMessageId,
          text: out.text,
          attachmentIds: [...out.attachmentIds],
          contextRefs: out.contextRefs.map((r) => ({ ...r })),
          state: 'queued',
          createdAt: this.now(),
        }),
      );
      this.announcer.announce(COPY['C-A11Y-9']);
    } else {
      this.change(chat, (s) =>
        addLocalUser(s, {
          clientMessageId,
          text: out.text,
          attachmentIds: [...out.attachmentIds],
          contextRefs: [...out.contextRefs],
          at: this.now(),
          local: 'sending',
          parentId: out.parentId ?? null,
          replaceFromId: out.editOf ?? null,
        }),
      );
    }
    // Sends reach the server one at a time, in the order typed: two posts in
    // flight at once could be queued out of order (CHAT-QUEUE-1). The
    // next send may go once this post has an answer, before any retry.
    const prior = this.sendOrder;
    let release!: () => void;
    this.sendOrder = new Promise<void>((r) => (release = r));
    try {
      let result: Awaited<ReturnType<AssistantChatService['send']>>;
      try {
        await prior;
        const id = await this.ensureConversation(chat);
        result = await withTimeout(
          this.api.send(id, {
            clientMessageId,
            text: out.text,
            attachmentIds: [...out.attachmentIds],
            contextRefs: out.contextRefs.map((r) => ({ kind: r.kind, id: r.id })),
            parentId: out.parentId ?? null,
            editOf: out.editOf ?? null,
            withdrawDraftIds: [...(out.withdrawDraftIds ?? [])],
            ...(out.deliver === 'steer' ? { deliver: 'steer' } : {}),
          } as Parameters<AssistantChatService['send']>[1]),
        );
      } finally {
        release();
      }
      if (result.queueItem) {
        // Another turn of yours runs (here or in another chat): it waits in the queue.
        const removed = this.pendingRemovals.delete(clientMessageId);
        const back = this.returning.has(clientMessageId) || removed;
        const edited = this.pendingEdits.get(clientMessageId);
        this.pendingEdits.delete(clientMessageId);
        this.change(chat, (s) => {
          const without = removeLocal(s, clientMessageId);
          if (!back) return settleQueueItem(without, result.queueItem as QueueItem);
          const items = without.queue.items.filter((q) => q.clientMessageId !== clientMessageId);
          return { ...without, queue: { ...without.queue, items } };
        });
        const item = result.queueItem as QueueItem;
        if (removed) {
          // Removed while it was still local: the server has it now, so remove it there too.
          const id = chat.id;
          if (id)
            void withTimeout(this.api.removeQueueItem(id, item.id)).catch(() => this.refetch());
        } else if (edited !== undefined && !back && edited !== item.text) {
          void this.editQueueItem(item.id, edited, chat);
        }
      } else {
        this.pendingRemovals.delete(clientMessageId);
        // The turn shows at once, before its first stream event (CHAT-STREAM-4).
        this.change(chat, (s) =>
          startSentRun(
            setLocal(s, clientMessageId, null, result.message?.id),
            result.turn,
            result.message?.id,
            this.now(),
          ),
        );
        if (this.shown(chat)) this.watchStall(true);
      }
    } catch (e) {
      if (out.deliver === 'steer' && e instanceof ApiError && e.status === 422) {
        // A server without send-now: the message waits in the queue instead.
        this.change(chat, (s) => ({
          ...s,
          queue: {
            ...s.queue,
            items: s.queue.items.filter((q) => q.clientMessageId !== clientMessageId),
          },
        }));
        return this.postNow(chat, clientMessageId, { ...out, deliver: 'queue' }, queued);
      }
      if (isUnauthorized(e)) {
        // Keep the message and send it after sign-in (CHAT-FAIL-13, CHAT-FAIL-26).
        if (await this.sessionPort.reauthenticate()) {
          this.reconnectNow();
          return this.post(chat, clientMessageId, out);
        }
      }
      if (queued) {
        this.change(chat, (s) => ({
          ...s,
          queue: {
            ...s.queue,
            items: s.queue.items.filter((q) => q.clientMessageId !== clientMessageId),
          },
        }));
        // A row the person removed while it was sent does not come back.
        if (this.pendingRemovals.delete(clientMessageId)) return;
        this.giveBack(chat, { text: out.text, attachmentIds: [...out.attachmentIds] });
        const reason = e instanceof ApiError ? e.message : t('the server did not answer');
        this.announcer.announce(COPY['C-QUEUE-bounced'](reason));
      } else if (!this.shows(chat, clientMessageId)) {
        // You left its chat, so no bubble can say Not sent: the text waits in its box.
        this.giveBack(chat, { text: out.text, attachmentIds: [...out.attachmentIds] });
      } else if (out.editOf != null) {
        // An edit that failed: the old branch comes back and the edit reopens (CHAT-CONV-19).
        this._state.update((s) => removeLocal(s, clientMessageId));
        if (out.attachmentIds.length) this.attachments.restore(this.draftKey, out.attachmentIds);
        await this.refetch();
        this.reopenEdit.set({ messageId: out.editOf, text: out.text });
        this.announcer.announce(COPY['C-EDIT-not-sent']);
      } else {
        this._state.update((s) => setLocal(s, clientMessageId, 'failed'));
        this.failed.set({ ...this.failed(), [clientMessageId]: out });
      }
    }
  }

  /** The bubble of this message is on screen. */
  private shows(chat: Chat, clientMessageId: string): boolean {
    return (
      this.shown(chat) && this._state().messages.some((m) => m.clientMessageId === clientMessageId)
    );
  }

  /** Outgoing bodies of failed sends, for Retry with the same id (CHAT-FAIL-7). */
  readonly failed = signal<Record<string, Outgoing>>({});

  async retrySend(clientMessageId: string): Promise<void> {
    const out = this.failed()[clientMessageId];
    if (!out) return;
    const { [clientMessageId]: _drop, ...rest } = this.failed();
    void _drop;
    this.failed.set(rest);
    await this.post(this.chat, clientMessageId, out);
  }

  /** Edit on a failed bubble: its text goes back to the composer. */
  editFailed(clientMessageId: string): void {
    const out = this.failed()[clientMessageId];
    if (!out) return;
    const { [clientMessageId]: _drop, ...rest } = this.failed();
    void _drop;
    this.failed.set(rest);
    this._state.update((s) => removeLocal(s, clientMessageId));
    this.giveBack(this.chat, { text: out.text, attachmentIds: [...out.attachmentIds] });
  }

  // ---- Turn controls -------------------------------------------------------------

  /**
   * Stop the running turn through the server (CHAT-FAIL-5). Idempotent: repeat
   * presses while stopping are ignored. "Stopping" shows at once and stays
   * until the turn ends; a failed or unanswered stop says so and Stop works
   * again (CHAT-CONV-3, CHAT-QUEUE-4).
   */
  async stop(from: 'composer' | 'elsewhere' = 'composer'): Promise<void> {
    const run = this._state().run;
    if (!run || this.stopping()) return;
    this.stopping.set(true);
    this.stoppingRun = run.runId;
    this.stopError.set(null);
    this.lastStopFrom.set(from);
    this.lastStopKey.set(run.answerKey);
    this.announcer.announce(COPY['C-STOP-stopping']);
    try {
      await withTimeout(this.api.stop(run.runId));
    } catch {
      if (this.stoppingRun === run.runId && this._state().run?.runId === run.runId) this.failStop();
      return;
    }
    // The server accepted; the turn should end soon. If it does not, say so.
    if (this.stopping() && this._state().run?.runId === run.runId) {
      if (this.stopTimer) clearTimeout(this.stopTimer);
      this.stopTimer = setTimeout(() => {
        this.stopTimer = null;
        if (this.stopping() && this._state().run?.runId === run.runId) this.failStop();
      }, CALL_TIMEOUT_MS);
    }
  }

  private stoppingRun: string | null = null;

  private failStop(): void {
    this.clearStopping();
    this.lastStopFrom.set(null);
    this.stopError.set(COPY['C-STOP-failed']);
    this.announcer.announce(COPY['C-STOP-failed']);
  }

  private clearStopping(): void {
    if (this.stopTimer) clearTimeout(this.stopTimer);
    this.stopTimer = null;
    if (this.stopping()) this.stopping.set(false);
    this.stoppingRun = null;
    if (!this._state().run && this.stopError()) this.stopError.set(null);
  }

  /**
   * Queue Escape (CHAT-QUEUE-3): every queued row back to the composer, in
   * order. Only rows the server confirms come back, so a row that already
   * started is never sent twice (CHAT-QUEUE-11). If the server cannot be
   * reached the rows stay queued and that is said.
   */
  async returnQueue(): Promise<boolean> {
    const chat = this.chat;
    const id = chat.id;
    const items = this._state().queue.items;
    if (!items.length) return false;
    // A row still marked local has its POST in flight: the server may already hold it.
    // Wait for those sends (each is time bounded), then hand back only what the server
    // confirms, so a queued message never comes back twice or runs after Escape.
    const locals = items.filter((q) => q.id.startsWith('local:'));
    for (const q of items) this.returning.add(q.clientMessageId);
    this._state.update((s) => ({ ...s, queue: { ...s.queue, items: [] } }));
    let confirmed: QueueItem[] = [];
    try {
      await Promise.allSettled(
        locals.map((q) => this.inflight.get(q.clientMessageId)).filter((x) => !!x),
      );
      if (id) {
        try {
          confirmed = (await withTimeout(this.api.returnQueue(id))) as unknown as QueueItem[];
        } catch {
          const remote = items.filter((q) => !q.id.startsWith('local:'));
          this.change(chat, (s) => ({
            ...s,
            queue: { ...s.queue, items: s.queue.items.length ? s.queue.items : remote },
          }));
          this.announcer.announce(COPY['C-QUEUE-return-failed']);
          void this.refetch();
          return true;
        }
      }
    } finally {
      for (const q of items) this.returning.delete(q.clientMessageId);
    }
    // A server snapshot sent before the return can show the rows again: drop them.
    const gone = new Set(confirmed.map((q) => q.clientMessageId));
    this.change(chat, (s) => ({
      ...s,
      queue: { ...s.queue, items: s.queue.items.filter((q) => !gone.has(q.clientMessageId)) },
    }));
    const returned = confirmed;
    if (!returned.length) return true;
    this.giveBack(chat, {
      text: returned
        .map((q) => q.text)
        .filter(Boolean)
        .join('\n\n'),
      attachmentIds: returned.flatMap((q) => q.attachmentIds),
    });
    this.announcer.announce(COPY['C-A11Y-6']);
    return true;
  }

  /** Edits saved while a row was still local, by client id: sent once the server has it. */
  private readonly pendingEdits = new Map<string, string>();

  /**
   * The id a row goes by now. A press can still carry the local id just after
   * the server confirmed the row, before the page drew it again.
   */
  private currentQueueId(itemId: string): string {
    if (!itemId.startsWith('local:')) return itemId;
    const clientMessageId = itemId.slice('local:'.length);
    const row = this._state().queue.items.find((q) => q.clientMessageId === clientMessageId);
    return row?.id ?? itemId;
  }

  async editQueueItem(rowId: string, text: string, chat = this.chat): Promise<void> {
    const itemId = this.currentQueueId(rowId);
    const id = chat.id;
    if (itemId.startsWith('local:')) {
      // The server does not have the row yet: the edit goes once it does.
      this.pendingEdits.set(itemId.slice('local:'.length), text);
    }
    this.change(chat, (s) => ({
      ...s,
      queue: {
        ...s.queue,
        items: s.queue.items.map((q) => (q.id === itemId ? { ...q, text } : q)),
      },
    }));
    if (id && !itemId.startsWith('local:')) {
      try {
        await this.holds.get(itemId);
        await withTimeout(this.api.updateQueueItem(id, itemId, text));
      } catch {
        await this.refetch();
      }
    }
  }

  /** Rows removed while still local, by client id: removed on the server once it has them. */
  private readonly pendingRemovals = new Set<string>();

  async removeQueueItem(rowId: string): Promise<void> {
    const itemId = this.currentQueueId(rowId);
    const id = this.conversationId;
    if (itemId.startsWith('local:')) {
      // The server does not have the row yet: it is removed there once it does.
      const clientMessageId = itemId.slice('local:'.length);
      this.pendingEdits.delete(clientMessageId);
      if (this.inflight.has(clientMessageId)) this.pendingRemovals.add(clientMessageId);
    }
    this._state.update((s) => ({
      ...s,
      queue: { ...s.queue, items: s.queue.items.filter((q) => q.id !== itemId) },
    }));
    this.announcer.announce(COPY['C-A11Y-20']);
    if (id && !itemId.startsWith('local:')) {
      try {
        await withTimeout(this.api.removeQueueItem(id, itemId));
      } catch {
        await this.refetch();
      }
    }
  }

  /**
   * Edit holds still on their way, by row. Save and Cancel wait for them: a
   * hold that lands after the save would lock the row for its whole lease.
   */
  private readonly holds = new Map<string, Promise<void>>();

  /** Hold a queued row on the server while it is edited (CHAT-QUEUE-2). Best effort. */
  async holdQueueItem(itemId: string): Promise<void> {
    const id = this.conversationId;
    if (!id || itemId.startsWith('local:')) return;
    // A failed hold is fine: the row may have started, and the queue panel
    // sees it leave and hands the text back.
    const hold = withTimeout(this.api.holdQueueItem(id, itemId)).then(
      () => undefined,
      () => undefined,
    );
    this.holds.set(itemId, hold);
    await hold;
    if (this.holds.get(itemId) === hold) this.holds.delete(itemId);
  }

  async releaseQueueItem(itemId: string): Promise<void> {
    const id = this.conversationId;
    if (!id || itemId.startsWith('local:')) return;
    try {
      await this.holds.get(itemId);
      await withTimeout(this.api.releaseQueueItem(id, itemId));
    } catch {
      // The hold is a lease: the server lets it go by itself.
    }
  }

  /** Text for the composer (a queued row that started while it was edited). */
  handBack(text: string, announce: string | null = null): void {
    this.giveBack(this.chat, { text, attachmentIds: [] });
    if (announce) this.announcer.announce(announce);
  }

  async releaseQueue(): Promise<void> {
    if (!this.conversationId) return;
    try {
      await withTimeout(this.api.releaseQueue(this.conversationId));
    } catch {
      await this.refetch();
    }
  }

  /** Asks the server about a turn. A failure is read out, or goes to `failed` instead. */
  private async turnCall(
    call: () => Promise<unknown>,
    failed = (message: string): void => this.announcer.announce(message),
  ): Promise<boolean> {
    try {
      await withTimeout(call());
      return true;
    } catch (e) {
      if (isUnauthorized(e) && (await this.sessionPort.reauthenticate()))
        return this.turnCall(call, failed);
      failed(e instanceof ApiError ? e.message : t('That did not work. Try again.'));
      return false;
    }
  }

  retryTurn(answer: ChatMessage): Promise<boolean> {
    return answer.runId
      ? this.turnCall(() => this.api.retry(answer.runId!, newClientId()))
      : Promise.resolve(false);
  }

  /** A new version of the answer; ``model`` runs that one version on another model (CHAT-MSG-9). */
  regenerate(
    answer: ChatMessage,
    withdrawDraftIds: string[] = [],
    model?: string,
  ): Promise<boolean> {
    if (answer.id === null) return Promise.resolve(false);
    this._state.update((s) => ({ ...s, needsRefetch: true }));
    return this.turnCall(() =>
      this.api.regenerate(answer.id!, newClientId(), withdrawDraftIds, model),
    );
  }

  continueTurn(answer: ChatMessage): Promise<boolean> {
    return answer.runId
      ? this.turnCall(() => this.api.continueTurn(answer.runId!))
      : Promise.resolve(false);
  }

  keepGoing(answer: ChatMessage): Promise<boolean> {
    return answer.runId
      ? this.turnCall(() => this.api.keepGoing(answer.runId!))
      : Promise.resolve(false);
  }

  refreshFigures(answer: ChatMessage): Promise<boolean> {
    return answer.runId
      ? this.turnCall(() => this.api.refresh(answer.runId!))
      : Promise.resolve(false);
  }

  /**
   * Answer the card a turn waits on. The card goes at once. When the answer
   * could not be sent it comes back with the reason, unless the turn went on,
   * and the stored chat then says whether the question is still open.
   */
  async resume(
    runId: string,
    interruptId: string,
    decision: 'confirm' | 'cancel' | 'accept' | 'decline',
    answer?: Record<string, unknown>,
  ): Promise<boolean> {
    const chat = this.chat;
    const { interrupts, watchedRunId } = this._state();
    const card = interrupts.find((i) => i.id === interruptId);
    this._state.update((s) => ({
      ...s,
      interrupts: s.interrupts.filter((i) => i.id !== interruptId),
    }));
    const ok = await this.turnCall(
      () => this.api.resume(runId, { interruptId, decision, answer: answer ?? null }),
      (message) => this.toasts.error(message),
    );
    if (ok || !card || this.chat !== chat) return ok;
    this._state.update((s) =>
      s.run || s.watchedRunId !== watchedRunId || s.interrupts.some((i) => i.id === interruptId)
        ? s
        : { ...s, interrupts: [...s.interrupts, card] },
    );
    void this.refetch();
    return false;
  }

  /** Switch the shown version of a message (CHAT-QUEUE-6, CHAT-MSG-5). */
  async switchVersion(messageId: number): Promise<boolean> {
    if (!this.conversationId || this.isRunning()) return false;
    const ok = await this.turnCall(() =>
      this.api.setActiveVersion(this.conversationId!, messageId),
    );
    if (ok) await this.refetch();
    return ok;
  }

  async branchImpact(fromMessageId: number) {
    if (!this.conversationId) return { pendingOrders: [], approvedOrders: [], writes: [] };
    try {
      return await withTimeout(this.api.branchImpact(this.conversationId, fromMessageId));
    } catch {
      return { pendingOrders: [], approvedOrders: [], writes: [] };
    }
  }

  async branchToNew(messageId: number): Promise<string | null> {
    try {
      const c = await withTimeout(this.api.branchToNew(messageId));
      return c.id;
    } catch (e) {
      this.announcer.announce(
        e instanceof ApiError ? e.message : t('Cannot copy this chat. Try again.'),
      );
      return null;
    }
  }

  async feedback(
    messageId: number,
    rating: 'up' | 'down' | null,
    note?: string,
    shareForReview = false,
  ): Promise<void> {
    this._state.update((s) => ({
      ...s,
      messages: s.messages.map((m) => (m.id === messageId ? { ...m, feedback: rating } : m)),
    }));
    try {
      await withTimeout(
        this.api.feedback(messageId, { rating, note: note ?? null, shareForReview }),
      );
    } catch {
      // Feedback is best effort; the thumb stays as pressed.
    }
  }

  /**
   * Undo a change the assistant made without asking (CHAT-TOOL-9). Returns
   * null when it was undone, else the plain reason to say. A change that was
   * already undone elsewhere reads as undone here too.
   */
  async undoChange(toolCallId: string): Promise<string | null> {
    const id = this.conversationId;
    if (!id) return t('Cannot undo right now. Try again.');
    try {
      await withTimeout(this.api.undoToolCall(id, toolCallId));
    } catch (err) {
      const code = err instanceof ApiError ? err.code : null;
      if (code !== 'already_undone') {
        return err instanceof ApiError && err.status === 409
          ? err.message
          : t('Cannot undo right now. Try again.');
      }
    }
    this._state.update((s) => markUndone(s, toolCallId));
    return null;
  }

  async toolResult(toolCallId: string): Promise<string | null> {
    try {
      const r = await withTimeout(this.api.toolResult(toolCallId));
      return typeof r === 'string' ? r : JSON.stringify(r, null, 2);
    } catch {
      return null;
    }
  }

  /**
   * The Thinking switch (CHAT-CONV-10): saved on the chat with the same patch
   * as the Tools sheet, so the session, the sheet and the header chip all
   * follow the server's conversation event. A new chat carries it on create.
   */
  async setThinking(on: boolean): Promise<void> {
    const before = this._state().conversation.thinking ?? false;
    this._state.update((s) => ({ ...s, conversation: { ...s.conversation, thinking: on } }));
    const id = this.conversationId;
    if (!id) return;
    try {
      await withTimeout(this.api.updateSettings(id, { thinking: on }));
    } catch (e) {
      this._state.update((s) => ({ ...s, conversation: { ...s.conversation, thinking: before } }));
      this.announcer.announce(
        e instanceof ApiError ? e.message : t('Could not change Thinking. Try again.'),
      );
    }
  }

  /**
   * Pick this chat's model (CHAT-MODEL-9, -10). Saved on the chat at once.
   * With no answer running the switch starts now; during an answer it waits
   * for the answer to end ("X after this answer") unless `stopFirst`, which
   * stops the answer by the usual Stop rules first ("Stop and switch").
   */
  async setModel(modelId: string, stopFirst = false): Promise<void> {
    const before = this._state().conversation.model ?? null;
    const def = this.model.defaultId();
    const value = modelId === def ? null : modelId;
    this._state.update((s) => ({ ...s, conversation: { ...s.conversation, model: value } }));
    const key = this.conversationId ?? this.draftKey;
    const id = this.conversationId;
    if (id) {
      try {
        await withTimeout(
          this.api.updateSettings(id, value ? { model: value } : { clearModel: true }),
        );
      } catch (e) {
        this._state.update((s) => ({ ...s, conversation: { ...s.conversation, model: before } }));
        this.announcer.announce(
          e instanceof ApiError ? e.message : t('Could not change the model. Try again.'),
        );
        return;
      }
    }
    if (this.isRunning()) {
      // Back to the model the answer runs on: nothing waits (CHAT-MODEL-10).
      this.model.setAfterAnswer(key, modelId === this.model.loaded() ? null : modelId);
      if (stopFirst) await this.stop('composer');
      return;
    }
    this.model.setAfterAnswer(key, null);
    await this.model.pick(modelId);
  }

  private async revertModel(to: string | null): Promise<void> {
    const def = this.model.defaultId();
    const value = !to || to === def ? null : to;
    if ((this._state().conversation.model ?? null) === value) return;
    this._state.update((s) => ({ ...s, conversation: { ...s.conversation, model: value } }));
    const id = this.conversationId;
    if (!id) return;
    try {
      await withTimeout(
        this.api.updateSettings(id, value ? { model: value } : { clearModel: true }),
      );
    } catch {
      // The server keeps the old pick; the next turn says why it cannot load.
    }
  }

  /**
   * Change what the assistant may do here (spec 5.5). Shown at once and saved
   * on the chat; a new chat saves it when it is stored. A server that does
   * not know `mode` yet gets the older Ask before changes switch for Ask and
   * Changes without asking.
   */
  /** The mode the composer shows for a chat not made yet (a locked mode shows as research). */
  private createMode: ChatMode | null = null;

  /** Sets the mode a new chat is created in: the one its pill shows (CHAT-SAFE-6). */
  newChatMode(mode: ChatMode): void {
    this.createMode = mode;
  }

  /** A new chat is made temporary (CHAT-PRIV-9): kept out of every list and erased soon. */
  private createTemporary = false;

  newChatTemporary(on: boolean): void {
    this.createTemporary = on;
  }

  async setMode(mode: ChatMode): Promise<boolean> {
    const before = this.mode();
    if (before === mode) return true;
    this.applyMode(mode);
    const id = this.conversationId;
    if (!id) return true;
    return this.saveMode(id, mode, before);
  }

  private applyMode(mode: ChatMode): void {
    this._state.update((s) => ({
      ...s,
      conversation: { ...s.conversation, mode, askBeforeChange: mode === 'ask' },
    }));
  }

  private async saveMode(id: string, mode: ChatMode, before: ChatMode): Promise<boolean> {
    try {
      await withTimeout(this.keysApi.setMode(id, mode));
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.status === 422 && mode !== 'research') {
        try {
          await withTimeout(this.keysApi.setAskBeforeChange(id, mode === 'ask'));
          return true;
        } catch {
          // Falls through to the revert below.
        }
      }
      if (this.conversationId === id) this.applyMode(before);
      this.announcer.announce(
        e instanceof ApiError && e.status !== 422
          ? e.message
          : t('Could not change what the assistant may do. Try again.'),
      );
      return false;
    }
  }

  /** Summarize from or up to a message (Rewind, spec 3.5). */
  async summarizeRange(range: {
    fromMessageId?: number;
    uptoMessageId?: number;
    note?: string;
  }): Promise<boolean> {
    const id = this.conversationId;
    if (!id) return false;
    const ok = await this.turnCall(() => this.keysApi.summarize(id, range));
    if (ok) await this.refetch();
    return ok;
  }

  /**
   * A side question, answered from this chat with no tools and not saved
   * (spec 3.5). `waiting` while another answer holds the model.
   */
  async btw(text: string): Promise<{ text: string } | { waiting: true } | { error: string }> {
    const id = this.conversationId;
    if (!id) return { error: t('Send a first message, then ask a side question.') };
    try {
      const r = await withTimeout(this.keysApi.btw(id, text), 60_000);
      if (r.waiting) return { waiting: true };
      return { text: r.text ?? '' };
    } catch (e) {
      return {
        error:
          e instanceof ApiError && e.status !== 404
            ? e.message
            : t('Side questions are not available on this server yet.'),
      };
    }
  }

  /** For tests and the view: replace the state (never used by production code paths). */
  setStateForTest(s: ChatState): void {
    this._state.set(s);
  }

  /**
   * A hidden tab shown again: what happened meanwhile, read before the chat
   * is marked seen (CHAT-FAIL-25). A failed read shows nothing.
   */
  async readAway(): Promise<void> {
    const id = this.conversationId;
    if (!id) return;
    try {
      const away = await withTimeout(Promise.resolve().then(() => this.api.away(id)));
      if (this.conversationId === id && away?.items?.length) this.away.set(away);
    } catch {
      // the lines are a courtesy: the chat itself still shows everything
    } finally {
      this.markSeen();
    }
  }

  /** The return lines go once you send (CHAT-FAIL-25). */
  dismissAway(): void {
    if (this.away()) this.away.set(null);
  }

  private markSeenSoon(): void {
    if (this.seenTimer) clearTimeout(this.seenTimer);
    this.seenTimer = setTimeout(() => {
      this.seenTimer = null;
      this.markSeen();
    }, SEEN_DEBOUNCE_MS);
  }

  /** Tell the server you saw this chat up to its last event, now. Never in a
   * hidden tab except at the moment it hides. */
  private markSeen(): void {
    const id = this.conversationId;
    if (!id || this.disposed || typeof document === 'undefined') return;
    if (this.seenTimer) clearTimeout(this.seenTimer);
    this.seenTimer = null;
    const leaving = document.visibilityState === 'hidden';
    if (leaving && this.hiddenSeen === id) return;
    this.hiddenSeen = leaving ? id : null;
    const seq = this._state().lastSeq;
    void Promise.resolve()
      .then(() => this.api.markSeen(id, seq))
      .catch(() => undefined);
  }
  /** The chat already marked seen as this tab hid: no more until it shows. */
  private hiddenSeen: string | null = null;

  dispose(): void {
    this.disposed = true;
    if (this.seenTimer) clearTimeout(this.seenTimer);
    if (this.restTimer) clearTimeout(this.restTimer);
    this.closeStream();
    this.batcher.dispose();
    this.listeners.forEach((off) => off());
    this.offlineTimers.forEach((t) => clearTimeout(t));
    if (this.stopTimer) clearTimeout(this.stopTimer);
    if (this.uploadWatch) clearInterval(this.uploadWatch);
    if (this.orderPoll) clearInterval(this.orderPoll);
    this.orderPoll = null;
  }
}
