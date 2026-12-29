// Ports between CONSOLE-CORE (stk-chat-view) and CONSOLE-SHELL (the page).
// SHELL provides implementations on assistant.page.ts; CORE injects them.
// Every port has an inert default so stk-chat-view works without SHELL.
import { InjectionToken, Signal, signal } from '@angular/core';
import { personZone } from '../../core/format/format';

export type ChipKind = 'text' | 'image' | 'video';
export type ChipState = 'reading' | 'uploading' | 'ready' | 'failed' | 'refused' | 'waiting_online';

export interface AttachmentChip {
  id: string; // local id; equals attachmentId once uploaded
  attachmentId: string | null;
  kind: ChipKind;
  name: string;
  sizeBytes: number;
  state: ChipState;
  reasonCode?: string; // maps to a C-ATT row
  progress?: number; // 0..1
  thumbnailUrl?: string; // blob: or same-origin
  seenByModel: boolean; // false for chips from earlier turns (C-ATT-12)
}

/** A stored attachment as a sent message names it (CHAT-ATT-12). */
export interface AttachmentRef {
  id: string;
  kind: ChipKind;
  name: string;
  sizeBytes: number;
}

export interface AttachmentsPort {
  chips(key: string): Signal<readonly AttachmentChip[]>;
  /** Uploads or reads still running for this composer. Send holds while > 0. */
  pendingCount(key: string): Signal<number>;
  addFiles(key: string, files: readonly File[]): void;
  addText(key: string, name: string, text: string): void;
  /** Ready attachment ids for a send; clears the tray. Failed and refused chips stay. */
  takeReady(key: string): readonly string[];
  /**
   * Puts chips back (Escape on the queue, edit in place, failed send,
   * Include again). `refs` names files this session never showed.
   */
  restore(key: string, attachmentIds: readonly string[], refs?: readonly AttachmentRef[]): void;
  remove(key: string, chipId: string): void;
}

export type SendBlockReason =
  'model_offline' | 'rate_limited' | 'daily_cap' | 'frozen' | 'not_configured' | 'remote_model';

export interface SendBlock {
  reason: SendBlockReason;
  until?: number; // server epoch ms for countdowns and reset times
  text?: string; // freeze reason
}

export interface ChatPrefs {
  singleKeyShortcuts: boolean;
  timeZone: string; // the person's zone
  locale: string;
}

export interface StatusPort {
  /** null while unknown. */
  sendBlock: Signal<SendBlock | null>;
  visionAvailable: Signal<boolean>;
  thinkingAvailable: Signal<boolean>;
  maxSteps: Signal<number>;
  envelopeResearchOnly: Signal<boolean>;
  prefs: Signal<ChatPrefs>;
  isAdmin: Signal<boolean>;
  /** A model load runs on the server since this time (ms), or null (the status check). */
  modelLoadingSince?: Signal<number | null>;
  /** The model's usual load time in seconds, or null while unknown (CHAT-STREAM-6). */
  modelLoadEstimateS?: Signal<number | null>;
  /** Trading is stopped (a halt covers you): the chat stays at Research only (C-ENV-6). */
  halted?: Signal<boolean>;
  /** You may write the journal (not a viewer): Save to journal shows (CHAT-MSG-10). */
  canWriteJournal?: Signal<boolean>;
}

export interface SkillPort {
  /** Opens the skill menu anchored to the composer, filtered by query (text after "/"). */
  openMenu(conversationId: string | null, query: string): void;
}

export interface SessionPort {
  /** Opens the sign-in sheet. Resolves true after a successful sign-in, false if dismissed. */
  reauthenticate(): Promise<boolean>;
}

export interface SheetStackPort {
  openCount: Signal<number>;
  /** Closes the top sheet, menu or dialog. Returns false when none was open. */
  closeTop(): boolean;
}

export interface AnnouncerPort {
  /** One visually hidden role="status" region for the whole page (CHAT-A11Y-1, CHAT-A11Y-5). */
  announce(text: string): void;
}

export const ATTACHMENTS_PORT = new InjectionToken<AttachmentsPort>('ATTACHMENTS_PORT', {
  factory: () => {
    const none = signal<readonly AttachmentChip[]>([]);
    const zero = signal(0);
    return {
      chips: () => none,
      pendingCount: () => zero,
      addFiles: () => undefined,
      addText: () => undefined,
      takeReady: () => [],
      restore: () => undefined,
      remove: () => undefined,
    };
  },
});

export const STATUS_PORT = new InjectionToken<StatusPort>('STATUS_PORT', {
  factory: () => ({
    sendBlock: signal(null),
    visionAvailable: signal(false),
    thinkingAvailable: signal(true),
    maxSteps: signal(8),
    envelopeResearchOnly: signal(true),
    prefs: signal({ singleKeyShortcuts: true, timeZone: personZone(), locale: 'en-GB' }),
    isAdmin: signal(false),
  }),
});

export const SKILL_PORT = new InjectionToken<SkillPort>('SKILL_PORT', {
  factory: () => ({ openMenu: () => undefined }),
});
export const SESSION_PORT = new InjectionToken<SessionPort>('SESSION_PORT', {
  factory: () => ({ reauthenticate: async () => false }),
});
export const SHEET_STACK = new InjectionToken<SheetStackPort>('SHEET_STACK', {
  factory: () => ({ openCount: signal(0), closeTop: () => false }),
});
/** Spacing between announcements so a screen reader reads each one (CHAT-A11Y-5). */
export const ANNOUNCE_GAP_MS = 150;

/**
 * Root singleton. CORE's <stk-announcer> renders `message` in the one
 * role="status" region. Announcements queue 150 ms apart and the region
 * empties before each one, so several in one frame are all read and the same
 * sentence twice is read twice.
 */
export class SimpleAnnouncer implements AnnouncerPort {
  readonly message = signal('');
  private readonly queue: string[] = [];
  private timer: ReturnType<typeof setTimeout> | null = null;

  announce(text: string): void {
    if (!text) return;
    this.queue.push(text);
    if (this.queue.length > 20) this.queue.splice(0, this.queue.length - 20);
    if (!this.timer) this.pump(true);
  }

  private pump(first = false): void {
    const next = this.queue.shift();
    if (next === undefined) {
      this.timer = null;
      return;
    }
    this.message.set('');
    this.timer = setTimeout(
      () => {
        this.message.set(next);
        this.timer = setTimeout(() => this.pump(), ANNOUNCE_GAP_MS);
      },
      first ? 0 : ANNOUNCE_GAP_MS / 3,
    );
  }
}
export const ANNOUNCER = new InjectionToken<SimpleAnnouncer>('ANNOUNCER', {
  providedIn: 'root',
  factory: () => new SimpleAnnouncer(),
});

/**
 * stk-chat-view (CONSOLE-CORE) public surface, for SHELL:
 *   <stk-chat-view
 *       [conversationId]="id | null"          // null = new chat, stored on first send
 *       [draftKey]="id ?? 'new'"
 *       [focusMessageId]="number | null"      // open at a message (search hit, Approvals link)
 *       [focusQuery]="string | null"          // a search hit's words, marked in that message
 *       (conversationCreated)="onCreated($event: string)"
 *       (conversationStored)="onStored($event: string)"   // stored while another chat is open
 *       (titleChanged)="...($event: string)">
 *     <ng-container stkEmptyState>...</ng-container>      // empty chat content
 *     <ng-container stkComposerTray>...</ng-container>    // attachment tray and context chips
 *     <ng-container stkComposerTools>...</ng-container>   // + menu and Skill button
 *   </stk-chat-view>
 * SHELL places CORE's <stk-announcer> once on the page; both lanes call inject(ANNOUNCER).announce().
 */
export const CHAT_VIEW_SELECTOR = 'stk-chat-view';

// ---- Model switching (CHAT-MODEL-*, CHAT-THINK-*) --------------------------------

export type SwitchPhase =
  | 'waiting'
  | 'unloading'
  | 'loading'
  | 'warming'
  | 'ready'
  | 'failed'
  | 'cancelled'
  | 'interrupted';

/** The phases a switch is still running in. */
export const OPEN_PHASES: readonly SwitchPhase[] = ['waiting', 'unloading', 'loading', 'warming'];

/** One model switch as the chat reads it (CHAT-MODEL-2). Times are epoch ms. */
export interface ModelSwitch {
  id: string;
  reason: 'pick' | 'turn' | 'warm' | 'fallback' | 'admin' | 'scheduled';
  /** You asked for it: only then can you cancel or retry it. */
  mine: boolean;
  fromModel: string | null;
  fromLabel: string | null;
  toModel: string | null;
  toLabel: string;
  status: SwitchPhase;
  createdAt: number;
  phaseStartedAt: number | null;
  /** When the loading phase started, for the elapsed seconds (CHAT-MODEL-3). */
  loadStartedAt: number | null;
  finishedAt: number | null;
  estimateS: number | null;
  firstLoads: boolean;
  slow: boolean;
  queuePosition: number | null;
  waitS: number | null;
  waitingForOtherChat: boolean;
  placement: 'gpu' | 'partial' | 'cpu' | null;
  errorCode: string | null;
  error: string | null;
  notice: string | null;
  retryAt: number | null;
  adminHint: string | null;
}

export type ModelState =
  'loaded' | 'loadable' | 'first_load' | 'not_installed' | 'load_failed' | 'locked';

/** One model the picker lists (CHAT-MODEL-31). */
export interface ModelChoice {
  id: string;
  label: string;
  hint: string;
  state: ModelState;
  stateText: string;
  estimateS: number | null;
  supportsThinking: boolean;
  supportsVision: boolean;
  research: boolean;
  /** Median seconds to the first answer word with Thinking on (CHAT-THINK-3). */
  thinkingFirstAnswerS: number | null;
}

/**
 * The shared model slot (one model fits the GPU). SHELL provides the real
 * store; the inert default has no models, so CORE shows no picker.
 */
export interface ModelPort {
  /** The app loads and unloads models; false: the server does it by itself. */
  managed: Signal<boolean>;
  models: Signal<readonly ModelChoice[]>;
  defaultId: Signal<string | null>;
  loaded: Signal<string | null>;
  loadedLabel: Signal<string | null>;
  placement: Signal<'gpu' | 'partial' | 'cpu' | null>;
  /** The switch to show: running now, or the last one of yours until dismissed. */
  current: Signal<ModelSwitch | null>;
  othersUsing: Signal<boolean>;
  busyMessage: Signal<string | null>;
  lockToDefault: Signal<boolean>;
  thinkingAllowed: Signal<boolean>;
  /** One line for a switch that ended while you were away (CHAT-MODEL-24). */
  awayLine: Signal<string | null>;
  /** A pick waiting for the running answer, per chat id (CHAT-MODEL-9). */
  afterAnswer: Signal<Readonly<Record<string, string>>>;
  /** Bumped to open the composer's picker (the header chip). */
  openRequests: Signal<number>;
  setAfterAnswer(chatKey: string, modelId: string | null): void;
  requestOpen(): void;
  /** Start loading a model for your chats. Resolves to the switch, or null when none was needed. */
  pick(modelId: string): Promise<ModelSwitch | null>;
  cancel(switchId: string): Promise<void>;
  retry(switchId: string): Promise<void>;
  /** Hide an ended switch's line. */
  dismiss(switchId: string): void;
  dismissAway(): void;
}

export const MODEL_PORT = new InjectionToken<ModelPort>('MODEL_PORT', {
  factory: () => ({
    managed: signal(false),
    models: signal([]),
    defaultId: signal(null),
    loaded: signal(null),
    loadedLabel: signal(null),
    placement: signal(null),
    current: signal(null),
    othersUsing: signal(false),
    busyMessage: signal(null),
    lockToDefault: signal(false),
    thinkingAllowed: signal(true),
    awayLine: signal(null),
    afterAnswer: signal({}),
    openRequests: signal(0),
    setAfterAnswer: () => undefined,
    requestOpen: () => undefined,
    pick: async () => null,
    cancel: async () => undefined,
    retry: async () => undefined,
    dismiss: () => undefined,
    dismissAway: () => undefined,
  }),
});
