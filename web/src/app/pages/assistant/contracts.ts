// Ports between CONSOLE-CORE (stk-chat-view) and CONSOLE-SHELL (the page).
// SHELL provides implementations on assistant.page.ts; CORE injects them.
// Every port has an inert default so stk-chat-view works without SHELL.
import { InjectionToken, Signal, signal } from '@angular/core';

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

export interface AttachmentsPort {
  chips(key: string): Signal<readonly AttachmentChip[]>;
  /** Uploads or reads still running for this composer. Send holds while > 0. */
  pendingCount(key: string): Signal<number>;
  addFiles(key: string, files: readonly File[]): void;
  addText(key: string, name: string, text: string): void;
  /** Ready attachment ids for a send; clears the tray. Failed and refused chips stay. */
  takeReady(key: string): readonly string[];
  /** Puts chips back (Escape on the queue, edit in place, failed send). */
  restore(key: string, attachmentIds: readonly string[]): void;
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
  timeZone: string; // default Europe/Berlin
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
    prefs: signal({ singleKeyShortcuts: true, timeZone: 'Europe/Berlin', locale: 'en-GB' }),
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
 *       (conversationCreated)="onCreated($event: string)"
 *       (titleChanged)="...($event: string)">
 *     <ng-container stkEmptyState>...</ng-container>      // empty chat content
 *     <ng-container stkComposerTray>...</ng-container>    // attachment tray and context chips
 *     <ng-container stkComposerTools>...</ng-container>   // + menu and Skill button
 *   </stk-chat-view>
 * SHELL places CORE's <stk-announcer> once on the page; both lanes call inject(ANNOUNCER).announce().
 */
export const CHAT_VIEW_SELECTOR = 'stk-chat-view';
