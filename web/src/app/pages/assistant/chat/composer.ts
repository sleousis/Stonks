import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type ElementRef,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
  viewChild,
} from '@angular/core';

import type { ChatMode } from '../../../api/assistant-events';
import { AssistantKeysService, type MentionItem } from '../../../api/assistant-keys.service';
import type { PageItem } from '../../../core/assistant/assistant-beside.service';
import { SessionService } from '../../../core/auth/session.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import {
  ANNOUNCER,
  ATTACHMENTS_PORT,
  MODEL_PORT,
  OPEN_PHASES,
  SHEET_STACK,
  STATUS_PORT,
} from '../contracts';
import { SkillStore } from '../skills/skill-store';
import { COPY as KEYS_COPY, copy as keysCopy } from '../shell/copy';
import type { SkillSummary } from '../shell/models';
import { RewindSheet, type RewindAction, type RewindRow } from '../shell/rewind-sheet';
import { CHAT_PLACE } from '../shell/chat-place';
import { isMac } from '../shell/shortcuts';
import { BtwPopover, type BtwState } from './btw-popover';
import { ChatSession } from './chat-session';
import { CommandPalette } from './command-palette';
import {
  ChatCommandBus,
  type CommandRequest,
  type PaletteRow,
  findCommand,
  mentionToken,
  paletteRows,
  parseCommand,
  slashToken,
} from './commands';
import { ComposerFooter, type ModeLocks, modeLabel, nextMode } from './composer-footer';
import {
  type KeyAction,
  KeyboardKind,
  altGraphHeld,
  caretPlace,
  composerKeyAction,
  isComposing,
} from './composer-keys';
import { COPY } from './copy';
import { firstChipText } from './follow-up-chips';
import { HistorySearch } from './history-search';
import { MentionPicker, type MentionRow, mentionRows } from './mention-picker';
import { HistoryWalker, PromptHistory, type SavedDraft } from './prompt-history';
import { ViewPrefs } from './view-prefs';
import { DraftStore } from './draft-store';
import { MODEL_COPY } from './model-copy';
import { ModelPicker } from './model-picker';
import { secretKind } from './secret-scan';
import { MAX_QUEUE } from './queue-panel';
import type { ContextRefChip } from './chat-state';
import { MAX_CHARS, sendView } from './send-reason';
import { withQuote } from './ask-about';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';
import { jsonCodec, readStored, removeStored, writeStored } from '../../../core/storage/stored';

/** A paste longer than this becomes a text attachment (CHAT-CONV-6). */
export const PASTE_TO_FILE_CHARS = MAX_CHARS;
/** Stop ignores taps this long after the button turned into Stop (CHAT-CONV-3). */
export const STOP_GUARD_MS = 400;
/** Mentions wait this long after the last key before asking the server (spec 5.7). */
export const MENTION_DEBOUNCE_MS = 150;

/** A stashed box, kept in sessionStorage per chat. */
const STASH = jsonCodec<SavedDraft>((v) =>
  v && typeof v === 'object' ? (v as SavedDraft) : undefined,
);
/** Characters a person never means to send: zero widths, soft hyphen, bidi controls. */
const INVISIBLE = /[\u200B-\u200D\u2060\uFEFF\u00AD\u202A-\u202E\u2066-\u2069]/g;

/** The text without invisible characters, and how many were removed (C-KEY-4). */
export function stripInvisible(text: string): { text: string; removed: number } {
  const removed = text.match(INVISIBLE)?.length ?? 0;
  return { text: removed ? text.replace(INVISIBLE, '') : text, removed };
}

type Popover = 'palette' | 'mention' | 'history' | 'btw' | null;

/**
 * The message box (spec 5). Enter sends, Shift+Enter is a newline, Send
 * turns into Queue while a turn runs and into Stop when empty. Every key
 * follows composerKeyAction: the slash palette, @ mentions, prompt history
 * and its search, Esc and Esc Esc, stash, expand and the mode cycle. Drafts
 * persist per chat (CHAT-CONV-4).
 */
@Component({
  imports: [
    ModelPicker,
    TranslatePipe,
    CommandPalette,
    MentionPicker,
    HistorySearch,
    BtwPopover,
    ComposerFooter,
    RewindSheet,
  ],
  selector: 'app-composer',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <!-- Files dropped anywhere on the box become chips (CHAT-CONV-5); the attach menu is the keyboard path. -->
    <div class="anchor">
      @switch (popover()) {
        @case ('palette') {
          <app-command-palette
            [rows]="paletteList()"
            [active]="active()"
            [query]="paletteQuery()"
            [listId]="id + '-list'"
            (hover)="active.set($event)"
            (pick)="pickPalette($event)"
          />
        }
        @case ('mention') {
          <app-mention-picker
            [rows]="mentionList()"
            [active]="active()"
            [loading]="mentionLoading()"
            [listId]="id + '-list'"
            (hover)="active.set($event)"
            (pick)="pickMention($event)"
          />
        }
        @case ('history') {
          <app-history-search
            [entries]="history.entries()"
            [conversationId]="conversationId()"
            [initialQuery]="text()"
            [timeZone]="status.prefs().timeZone"
            (choose)="takeHistory($event, false)"
            (sendNow)="takeHistory($event, true)"
            (closed)="closePopover()"
          />
        }
        @case ('btw') {
          <app-btw-popover
            [question]="btwQuestion()"
            [state]="btwState()"
            (closed)="closePopover()"
          />
        }
      }
      <div
        class="box"
        [class.over]="view().over"
        [class.focus]="focused()"
        [class.expanded]="expanded()"
        (dragover)="onDragOver($event)"
        (drop)="onDrop($event)"
      >
        <ng-content select="[stkComposerTray]" />
        @if (refs().length || stashed()) {
          <ul class="refs">
            @for (r of refs(); track r.kind + r.id) {
              <li class="ref">
                <span class="ref-label">&#64;{{ r.label }}</span>
                <button
                  type="button"
                  class="ref-x"
                  [attr.aria-label]="('Remove' | t) + ' ' + r.label"
                  (click)="removeRef(r)"
                >
                  <svg viewBox="0 0 12 12" width="10" height="10" aria-hidden="true">
                    <path
                      d="M3 3l6 6M9 3l-6 6"
                      stroke="currentColor"
                      stroke-width="1.5"
                      stroke-linecap="round"
                    />
                  </svg>
                </button>
              </li>
            }
            @if (stashed()) {
              <li class="ref stash">
                <span class="ref-label">{{ stashWord }}</span>
                <button type="button" class="ref-btn" (click)="restoreStash()">
                  {{ unstashWord }}
                </button>
              </li>
            }
          </ul>
        }
        <label class="visually-hidden" [for]="id">{{ boxLabel }}</label>
        <textarea
          #field
          class="field"
          [id]="id"
          rows="1"
          dir="auto"
          [attr.enterkeyhint]="touchKeyboard() ? 'enter' : 'send'"
          autocomplete="off"
          [attr.aria-describedby]="id + '-why ' + id + '-keys'"
          [attr.aria-autocomplete]="listOpen() ? 'list' : null"
          [attr.aria-controls]="listOpen() ? id + '-list' : null"
          [attr.aria-activedescendant]="
            listOpen() && active() >= 0 ? id + '-list-opt-' + active() : null
          "
          [placeholder]="placeholder()"
          [value]="text()"
          (input)="onInput($event)"
          (keydown)="onKey($event)"
          (paste)="onPaste($event)"
          (pointerdown)="onPointer($any($event).pointerType)"
          (focus)="focused.set(true)"
          (blur)="onBlur()"
        ></textarea>
        <div class="bar">
          <ng-content select="[stkComposerTools]" />
          <app-model-picker [draftKey]="draftKey()" />
          @if (thinkingShown()) {
            <button
              type="button"
              class="tool switch"
              role="switch"
              [attr.aria-checked]="thinking() && !thinkingBlock()"
              [attr.aria-disabled]="thinkingBlock() ? 'true' : null"
              [attr.aria-describedby]="id + '-think'"
              (click)="toggleThinking()"
            >
              <span class="track" aria-hidden="true"><span class="knob"></span></span>
              {{ thinkingWord | t }}
            </button>
          }
          <span class="spacer"></span>
          <button
            type="button"
            class="tool icon expand"
            [attr.aria-pressed]="expanded()"
            [attr.aria-label]="expanded() ? expandWords[1] : expandWords[0]"
            (click)="toggleExpand()"
          >
            <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
              @if (expanded()) {
                <path
                  d="M6 2v4H2M10 14v-4h4M6 6 2 2M10 10l4 4"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.5"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                />
              } @else {
                <path
                  d="M2 6V2h4M14 10v4h-4M2 2l4 4M14 14l-4-4"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.5"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                />
              }
            </svg>
          </button>
          @if (view().counter) {
            <span class="counter num" [class.bad]="view().over" aria-hidden="true">{{
              view().counter
            }}</span>
          }
          <button
            type="button"
            class="send"
            [attr.data-mode]="view().mode"
            [class.guard]="stopGuard()"
            [class.stopping]="stoppingNow()"
            [attr.aria-disabled]="view().disabled || stoppingNow() ? 'true' : null"
            [attr.aria-describedby]="id + '-why'"
            [attr.aria-label]="sendLabel()"
            (click)="primary()"
          >
            @switch (view().mode) {
              @case ('stop') {
                <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
                  <rect x="3" y="3" width="10" height="10" rx="1.5" fill="currentColor" />
                </svg>
              }
              @case ('queue') {
                <span>{{ queueWord }}</span>
              }
              @default {
                <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
                  <path
                    d="M8 13V3M3.5 7.5 8 3l4.5 4.5"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.8"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                </svg>
              }
            }
          </button>
        </div>
      </div>
    </div>
    <app-composer-footer
      [mode]="shownMode()"
      [locks]="locks()"
      [verbose]="viewPrefs.verbose()"
      [lockNote]="lockNote()"
      (cycle)="cycleMode()"
      (history)="openHistory()"
      (shortcuts)="bus.run({ id: 'shortcuts', arg: '' })"
      (verboseToggle)="viewPrefs.toggleVerbose()"
      (model)="bus.run({ id: 'model', arg: '' })"
      [expanded]="expanded()"
      (expand)="toggleExpand()"
    />
    <p class="why" [id]="id + '-why'" [class.hidden]="!whyShown()">{{ whyText() }}</p>
    <p class="visually-hidden" [id]="id + '-keys'">{{ keysText }} {{ ghostHelp() }}</p>
    <app-rewind-sheet
      [open]="rewindOpen()"
      [messages]="rewindRows()"
      [timeZone]="status.prefs().timeZone"
      [impact]="impactFor"
      (chosen)="onRewind($event)"
      (dismiss)="closeRewind()"
    />
    @if (afterNote(); as a) {
      <!-- On a phone the picker button shortens; this keeps the queued pick readable (CHAT-MODEL-9). -->
      <p class="after-note" aria-hidden="true">{{ a }}</p>
    }
    <p class="think-note" [id]="id + '-think'" [class.visually-hidden]="!thinkingNoteShown()">
      {{ thinkingNote() }}
    </p>
    @if (view().over) {
      <p class="visually-hidden">{{ view().counter }}</p>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .box {
      display: flex;
      flex-direction: column;
      gap: var(--space-1);
      padding: var(--space-2) var(--space-2) var(--space-2) var(--space-3);
      border: 1px solid var(--rule-control);
      border-radius: var(--r-sheet);
      background: var(--raise);
      box-shadow: var(--shadow-1, none);
    }
    .anchor {
      position: relative;
    }
    .box.focus {
      border-color: var(--accent);
    }
    .box.expanded .field {
      min-height: min(60dvh, 32rem);
      max-height: min(70dvh, 40rem);
    }
    .refs {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .ref {
      display: inline-flex;
      align-items: center;
      gap: 2px;
      max-width: 100%;
      padding: 0 0 0 var(--space-2);
      border: 1px solid var(--rule);
      border-radius: var(--r-tag);
      background: var(--sunk);
      font-size: var(--text-xs);
    }
    .ref-label {
      overflow: hidden;
      font-family: var(--font-mono);
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .ref.stash .ref-label {
      font-family: inherit;
      color: var(--ink-2);
    }
    .ref-x,
    .ref-btn {
      display: inline-grid;
      place-items: center;
      min-width: 24px;
      min-height: 24px;
      border: 0;
      background: transparent;
      color: var(--ink-2);
      font: inherit;
      font-size: var(--text-xs);
      cursor: pointer;
    }
    .ref-btn {
      padding: 0 var(--space-2);
      color: var(--accent);
    }
    .ref-x:focus-visible,
    .ref-btn:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 1px;
    }
    .icon {
      display: inline-grid;
      place-items: center;
      min-width: 32px;
      padding: 0;
      border-color: transparent;
    }
    @media (pointer: coarse) {
      .ref-x,
      .ref-btn {
        min-width: var(--touch-min);
        min-height: var(--touch-min);
      }
    }
    .box.over {
      border-color: var(--down);
    }
    .field {
      display: block;
      width: 100%;
      min-height: 24px;
      max-height: min(40vh, 18rem);
      padding: var(--space-1) 0;
      border: 0;
      outline: none;
      background: transparent;
      color: var(--ink);
      font: inherit;
      line-height: 1.5;
      resize: none;
      overflow-y: auto;
      field-sizing: content;
    }
    @media (pointer: coarse) {
      .field {
        min-height: var(--touch-min);
        padding-block: 10px;
        font-size: var(--text-lg);
      }
    }
    .bar {
      /* One row on a phone too: the model name shortens before Send moves down. */
      display: flex;
      flex-wrap: nowrap;
      align-items: center;
      gap: var(--space-2);
      min-width: 0;
    }
    .spacer {
      flex: 1;
    }
    @media (pointer: coarse) {
      /* The model name shortens, but its button never drops under a 44 px target. */
      app-model-picker {
        min-width: var(--touch-min);
      }
    }
    .tool {
      min-height: 32px;
      padding: 0 var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-pill);
      background: transparent;
      color: var(--ink-2);
      font: inherit;
      font-size: var(--text-xs);
      cursor: pointer;
    }
    .switch {
      flex: none;
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      padding-left: var(--space-2);
    }
    .track {
      position: relative;
      display: inline-block;
      width: 24px;
      height: 14px;
      border-radius: var(--r-pill);
      background: var(--rule-control);
      transition: background var(--dur-fast) var(--ease-out);
    }
    .knob {
      position: absolute;
      top: 2px;
      left: 2px;
      width: 10px;
      height: 10px;
      border-radius: 50%;
      background: var(--raise);
      transition: transform var(--dur-fast) var(--ease-out);
    }
    .switch[aria-checked='true'] {
      border-color: var(--accent);
      color: var(--accent);
    }
    .switch[aria-checked='true'] .track {
      background: var(--accent);
    }
    .switch[aria-checked='true'] .knob {
      transform: translateX(10px);
    }
    .switch[aria-disabled='true'] {
      color: var(--muted);
      cursor: not-allowed;
    }
    @media (prefers-reduced-motion: reduce) {
      .track,
      .knob {
        transition: none;
      }
    }
    .after-note {
      display: none;
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    @media (max-width: 480px) {
      .after-note {
        display: block;
      }
      /* Expand moves into the footer's More, and the bar's padding tightens,
         so the model's whole name fits (CHAT-PHONE-19). */
      .tool.expand,
      .spacer {
        display: none;
      }
      .bar {
        gap: var(--space-1);
      }
      .bar .send {
        margin-inline-start: auto;
      }
      .tool:not(.icon) {
        padding: 0 var(--space-2);
      }
    }
    /* The panel beside a page is as narrow as a phone at every screen width
       (CHAT-PHONE-16): Alt+G still expands the box, and so does the full page. */
    :host-context(.beside) .tool.expand,
    :host-context(.beside) .spacer {
      display: none;
    }
    :host-context(.beside) .bar {
      gap: var(--space-1);
    }
    :host-context(.beside) .bar .send {
      margin-inline-start: auto;
    }
    :host-context(.beside) .tool:not(.icon) {
      padding: 0 var(--space-2);
    }
    .think-note {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .counter {
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-2xs);
      font-variant-numeric: tabular-nums;
    }
    .counter.bad {
      color: var(--down);
    }
    .send {
      display: inline-grid;
      place-items: center;
      min-width: 36px;
      height: 36px;
      padding: 0 var(--space-2);
      border: 0;
      border-radius: var(--r-ctl);
      background: var(--ink);
      color: var(--bg);
      font: inherit;
      font-size: var(--text-sm);
      font-weight: var(--weight-label);
      cursor: pointer;
    }
    .send[data-mode='queue'] {
      padding: 0 var(--space-3);
    }
    .send[aria-disabled='true'] {
      background: var(--sunk);
      color: var(--muted);
      cursor: not-allowed;
    }
    /* Stop ignores taps for its first 400 ms: drawn inactive so a quick tap reads as not yet. */
    .send.guard {
      opacity: 0.55;
      cursor: default;
    }
    .send.stopping {
      cursor: progress;
    }
    /* Forced colours drop the fill: a frame keeps the button, dashes and grey text its waiting state (CHAT-A11Y-17). */
    @media (forced-colors: active) {
      .send {
        border: 1px solid ButtonText;
      }
      .send[aria-disabled='true'] {
        border-color: GrayText;
        color: GrayText;
      }
      .send.guard,
      .send.stopping {
        border-style: dashed;
      }
    }
    .send:focus-visible,
    .tool:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .send,
      .tool {
        min-width: var(--touch-min);
        min-height: var(--touch-min);
        height: var(--touch-min);
      }
    }
    .why {
      min-height: 1.25rem;
      margin: var(--space-1) 0 0;
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .why.hidden {
      visibility: hidden;
    }
    .num {
      font-family: var(--font-mono);
    }
  `,
})
export class Composer {
  /** The draft and attachment key: the conversation id or `new`. */
  readonly draftKey = input.required<string>();
  readonly conversationId = input<string | null>(null);
  /** A sent or queued message is open for editing (Escape cancels it first). */
  readonly editing = input(false);
  readonly otherChatRunning = input(false);
  readonly online = input(true);

  readonly editLast = output<void>();
  readonly editLastQueued = output<void>();
  readonly cancelEdit = output<void>();
  readonly sent = output<void>();

  private readonly session = inject(ChatSession);
  private readonly attachments = inject(ATTACHMENTS_PORT);
  private readonly statusRef = inject(STATUS_PORT);
  private readonly model = inject(MODEL_PORT);
  private readonly sheets = inject(SHEET_STACK);
  private readonly announcer = inject(ANNOUNCER);
  private readonly drafts = inject(DraftStore);
  private readonly place = inject(CHAT_PLACE);
  private readonly confirm = inject(ConfirmService, { optional: true });
  private readonly field = viewChild<ElementRef<HTMLTextAreaElement>>('field');

  // ---- keys (composer)
  /** Rewind's "Restore conversation": open this message for an edit in place. */
  readonly rewindEdit = output<{ messageId: number; text: string }>();
  protected readonly bus = inject(ChatCommandBus);
  protected readonly history = inject(PromptHistory);
  protected readonly viewPrefs = inject(ViewPrefs);
  protected readonly status = this.statusRef;
  private readonly keysApi = inject(AssistantKeysService, { optional: true });
  private readonly skillStore = inject(SkillStore, { optional: true });
  private readonly me = inject(SessionService, { optional: true });
  private readonly mac = isMac();
  protected readonly boxLabel = t('Message the assistant');
  protected readonly keysText = t('Enter sends. Shift+Enter adds a line. ? for shortcuts.');
  protected readonly stashWord = KEYS_COPY['C-KEY-3'];
  protected readonly unstashWord = KEYS_COPY['C-KEY-unstash'];
  protected readonly expandWords = KEYS_COPY['C-EXPAND-1'];

  protected readonly popover = signal<Popover>(null);
  protected readonly active = signal(-1);
  /** Where the "/" or "@" token starts, and what follows it. */
  private token: { start: number; query: string } | null = null;
  protected readonly paletteQuery = signal('');
  protected readonly paletteList = computed<PaletteRow[]>(() =>
    paletteRows(this.paletteQuery(), this.skillStore?.skills() ?? []),
  );
  private readonly mentionQuery = signal('');
  private readonly mentionItems = signal<readonly MentionItem[]>([]);
  protected readonly mentionLoading = signal(false);
  private readonly mentionExpanded = signal<string | null>(null);
  protected readonly mentionList = computed<MentionRow[]>(() =>
    mentionRows(this.mentionItems(), this.mentionQuery(), this.mentionExpanded()),
  );
  private mentionTimer: ReturnType<typeof setTimeout> | null = null;
  private mentionAsk = 0;
  protected readonly listOpen = computed(
    () => this.popover() === 'palette' || this.popover() === 'mention',
  );
  /** Items picked with @, sent as typed references. */
  readonly refs = signal<readonly ContextRefChip[]>([]);
  private escArmedAt: number | null = null;
  private walker: HistoryWalker | null = null;
  protected readonly stashed = signal(false);
  protected readonly expanded = signal(false);
  protected readonly btwQuestion = signal('');
  protected readonly btwState = signal<BtwState>({ kind: 'asking' });
  protected readonly rewindOpen = signal(false);
  protected readonly lockNote = signal<string | null>(null);
  private imageCount = 0;
  /** A send-time notice (invisible characters removed), until the next input. */
  private readonly sendNote = signal<string | null>(null);

  /** Steps of the mode cycle that cannot be picked now, with why (spec 5.5). */
  protected readonly locks = computed<ModeLocks>(() => {
    const halted = this.statusRef.halted?.() ?? false;
    const frozen = this.statusRef.sendBlock()?.reason === 'frozen';
    if (halted || frozen) {
      const why = frozen
        ? t('The assistant is paused, so it stays at Research only.')
        : t('Trading is stopped, so the assistant stays at Research only.');
      return { ask: why, auto: why };
    }
    const role = (this.me?.me?.() as { role?: string } | null | undefined)?.role;
    // A viewer stays at Research only, as the server allows (guard.modes_allowed).
    if (role === 'viewer') return { ask: COPY['C-ENV-4'], auto: COPY['C-ENV-4'] };
    return {};
  });
  /** The mode shown: a locked mode shows as Research only, which the server enforces. */
  protected readonly shownMode = computed<ChatMode>(() => {
    const m = this.session.mode();
    return this.locks()[m] ? 'research' : m;
  });

  protected readonly id = `composer-${Math.random().toString(36).slice(2, 8)}`;
  /** The first follow-up chip on screen: Tab in an empty box takes it, unsent (CHAT-KEY-8). */
  protected readonly ghost = computed(() =>
    firstChipText(this.session.messages(), this.session.isRunning()),
  );
  /** The empty box names the key where there is one: a touch keyboard has no Tab. */
  protected readonly placeholder = computed(() => {
    const ghost = this.touchKeyboard() ? null : this.ghost();
    return ghost ? t('{text} (Tab)', { text: ghost }) : COPY['C-SEND-13'];
  });
  protected readonly ghostHelp = computed(() => {
    const ghost = this.ghost();
    return ghost ? t('In an empty box, Tab writes: {text}', { text: ghost }) : '';
  });
  protected readonly queueWord = COPY['C-SEND-queue'];
  protected readonly kind = new KeyboardKind();
  protected readonly focused = signal(false);
  readonly text = signal('');
  /** Typed during the running turn (focus rule for suggested orders, CHAT-A11Y-6). */
  readonly typedDuringTurn = signal(false);
  private stopSince = 0;
  /** Stop is in its 400 ms guard (CHAT-CONV-3). */
  protected readonly stopGuard = signal(false);
  /** The device types on a touch keyboard: Enter is a newline there (CHAT-PHONE-6). */
  protected readonly touchKeyboard = signal(false);
  /** Send was pressed on an empty box: only then does "Type a message first." show. */
  private readonly triedEmpty = signal(false);
  /** Up while a turn runs: the reason shows until the text changes or the turn ends. */
  private readonly editBlocked = signal(false);
  protected readonly stoppingNow = computed(
    () => this.view().mode === 'stop' && this.session.stopping(),
  );

  protected readonly thinkingWord = MODEL_COPY.thinking;
  protected readonly afterNote = computed(() => {
    const key = this.session.state().conversationId ?? this.draftKey();
    const id = this.model.afterAnswer()[key];
    const m = id ? this.model.models().find((x) => x.id === id) : undefined;
    return m ? MODEL_COPY.afterAnswer(m.label) : null;
  });
  /** The chat's model, from the catalog (null when the server lists none). */
  private readonly chatModel = computed(() => {
    const id = this.session.modelId();
    return this.model.models().find((m) => m.id === id) ?? null;
  });
  /** Thinking shows when a model here can think, as the server says (CHAT-THINK-7). */
  protected readonly thinkingShown = computed(() => {
    const models = this.model.models();
    return models.length
      ? models.some((m) => m.supportsThinking)
      : this.statusRef.thinkingAvailable();
  });
  /** Why Thinking cannot be on for this chat now, or null (CHAT-THINK-7, CHAT-THINK-9). */
  protected readonly thinkingBlock = computed(() => {
    if (!this.model.thinkingAllowed()) return MODEL_COPY.thinkingAdminOff;
    const m = this.chatModel();
    if (m && !m.supportsThinking) return MODEL_COPY.thinkingUnsupported(m.label);
    return null;
  });
  /** The chat keeps the person's choice; a model that cannot think shows it off (CHAT-THINK-7). */
  protected readonly thinking = computed(() => this.session.state().conversation.thinking ?? false);
  /** Shown after turning Thinking on, or after pressing it while it cannot turn on. */
  private readonly thinkingSaid = signal<string | null>(null);
  protected readonly thinkingNote = computed(
    () => this.thinkingSaid() ?? this.thinkingBlock() ?? '',
  );
  protected readonly thinkingNoteShown = computed(() => this.thinkingSaid() !== null);
  private readonly chips = computed(() => this.attachments.chips(this.draftKey())());
  private readonly pendingUploads = computed(() =>
    this.attachments.pendingCount(this.draftKey())(),
  );

  readonly view = computed(() =>
    sendView({
      text: this.text(),
      readyChips: this.chips().filter((c) => c.state === 'ready').length,
      pendingUploads: this.pendingUploads(),
      online: this.online(),
      block: this.statusRef.sendBlock(),
      running: this.session.isRunning(),
      otherChatRunning: this.otherChatRunning(),
      queueFull: this.session.queue().items.length >= MAX_QUEUE,
      now: this.session.now(),
      timeZone: this.statusRef.prefs().timeZone,
      locale: this.statusRef.prefs().locale,
    }),
  );
  /** The button's mode alone, so effects on it run only when it changes. */
  private readonly mode = computed(() => this.view().mode);
  protected readonly whyText = computed(() => {
    const note = this.sendNote();
    if (note) return note;
    if (this.editBlocked() && this.session.isRunning()) return COPY['C-EDIT-3'];
    return this.view().reason ?? this.view().note ?? '';
  });
  /** An empty box keeps its reason for screen readers only, until a send is tried. */
  protected readonly whyShown = computed(() => {
    const text = this.whyText();
    if (!text) return false;
    return text !== COPY['C-SEND-1'] || this.triedEmpty();
  });
  protected readonly sendLabel = computed(() => {
    const m = this.view().mode;
    if (this.stoppingNow()) return COPY['C-STOP-stopping-short'];
    return m === 'stop'
      ? COPY['C-SEND-14-stop']
      : m === 'queue'
        ? t('Queue message')
        : COPY['C-SEND-14-send'];
  });

  constructor() {
    // A chat not made yet is created in the mode its pill shows (CHAT-SAFE-6).
    effect(() => {
      const m = this.shownMode();
      untracked(() => this.session.newChatMode(m));
    });
    // Load the draft for each chat key (CHAT-CONV-4).
    effect(() => {
      const key = this.draftKey();
      untracked(() => {
        const d = this.drafts.load(key);
        this.text.set(d.text);
        if (d.attachmentIds.length) this.attachments.restore(key, d.attachmentIds);
      });
    });
    // Text handed back by the session (queue Escape, a held send that gave up).
    effect(() => {
      const r = this.session.returned();
      if (!r) return;
      untracked(() => {
        this.text.set(
          r.quote
            ? withQuote(r.text, this.text())
            : r.suggestion
              ? [this.text().trimEnd(), r.text].filter(Boolean).join('\n\n')
              : [r.text, this.text()].filter(Boolean).join('\n\n'),
        );
        this.session.returned.set(null);
        this.persist();
        this.focus();
      });
    });
    // Stop ignores taps for a moment after it appears (no accidental stop on a double tap),
    // and is drawn inactive for that moment.
    // Tracks the mode alone: view() changes with every streamed event (it reads the
    // session clock), and re-running here then would restart the guard and swallow Stop.
    let guardTimer: ReturnType<typeof setTimeout> | null = null;
    effect(() => {
      const stop = this.mode() === 'stop';
      untracked(() => {
        if (guardTimer) clearTimeout(guardTimer);
        guardTimer = null;
        if (!stop) {
          this.stopGuard.set(false);
          return;
        }
        this.stopSince = Date.now();
        this.stopGuard.set(true);
        guardTimer = setTimeout(() => this.stopGuard.set(false), STOP_GUARD_MS);
      });
    });
    effect(() => {
      if (!this.session.isRunning())
        untracked(() => {
          this.typedDuringTurn.set(false);
          this.editBlocked.set(false);
        });
    });
    // A stash and the picked items belong to each chat's box.
    let shownKey: string | null = null;
    effect(() => {
      const key = this.draftKey();
      const item = this.place.item();
      untracked(() => {
        const first = shownKey === null;
        const moved = shownKey !== key;
        if (moved) {
          shownKey = key;
          this.stashed.set(this.readStash(key) !== null);
          this.refs.set([]);
          this.closePopover(false);
          this.walker = null;
        }
        // The page's own item (CHAT-CONV-13): on opening, in a new chat, and when
        // the page beside the chat changes. Removed by hand, it stays removed.
        const other = item?.kind !== this.pageItem?.kind || item?.id !== this.pageItem?.id;
        if (other) this.dropPageItem();
        if (item && (first || other || (moved && key === 'new'))) this.addPageItem(item);
      });
    });
    const offBus = this.bus.listen((r) => this.onCommand(r));
    const onHide = () => this.drafts.saveNow(this.draftKey(), this.draft());
    if (typeof window !== 'undefined') window.addEventListener('pagehide', onHide);
    inject(DestroyRef).onDestroy(() => {
      if (guardTimer) clearTimeout(guardTimer);
      if (this.mentionTimer) clearTimeout(this.mentionTimer);
      offBus();
      onHide();
      if (typeof window !== 'undefined') window.removeEventListener('pagehide', onHide);
    });
  }

  focus(): void {
    this.field()?.nativeElement.focus();
  }

  setText(text: string): void {
    this.text.set(text);
    this.persist();
  }

  /** Text and uploaded chips, saved together so a reload keeps both (CHAT-CONV-4). */
  private draft(): { text: string; attachmentIds: string[] } {
    const ids = this.attachments
      .chips(this.draftKey())()
      .map((c) => c.attachmentId)
      .filter((x): x is string => !!x);
    return { text: this.text(), attachmentIds: ids };
  }

  protected onPointer(type: string): void {
    this.kind.pointer(type);
    this.touchKeyboard.set(this.kind.touch());
  }

  protected onInput(e: Event): void {
    const box = e.target as HTMLTextAreaElement;
    this.text.set(box.value);
    this.triedEmpty.set(false);
    this.editBlocked.set(false);
    this.sendNote.set(null);
    this.lockNote.set(null);
    this.walker = null;
    this.escArmedAt = null;
    if (this.session.isRunning()) this.typedDuringTurn.set(true);
    this.persist();
    this.updateToken(box.value, box.selectionStart ?? box.value.length);
  }

  /** Open, filter or close the palette or the mention picker for the token at the caret. */
  private updateToken(value: string, caret: number): void {
    const slash = slashToken(value, caret);
    const at = slash ? null : mentionToken(value, caret);
    const owned = this.popover();
    if (slash && owned !== 'history' && owned !== 'btw') {
      this.token = slash;
      this.paletteQuery.set(slash.query);
      if (owned !== 'palette') {
        this.popover.set('palette');
        void this.skillStore?.load();
      }
      const n = this.paletteList().length;
      this.active.set(n ? 0 : -1);
      this.announcer.announce(keysCopy.cmdCount(n));
      return;
    }
    if (at && owned !== 'history' && owned !== 'btw') {
      this.token = at;
      if (owned !== 'mention') {
        this.popover.set('mention');
        this.mentionExpanded.set(null);
      }
      this.mentionQuery.set(at.query);
      this.askMentions(at.query);
      return;
    }
    if (owned === 'palette' || owned === 'mention') this.closePopover(false);
  }

  /** Fuzzy mentions from the server, 150 ms after the last key (spec 5.7). */
  private askMentions(q: string, limit = 9): void {
    if (this.mentionTimer) clearTimeout(this.mentionTimer);
    this.mentionLoading.set(true);
    const ask = ++this.mentionAsk;
    this.mentionTimer = setTimeout(async () => {
      this.mentionTimer = null;
      try {
        const page = (await this.keysApi?.mentions(q, limit)) ?? { items: [], skipped: [] };
        if (ask !== this.mentionAsk) return;
        this.mentionItems.set(page.items);
        const rows = this.mentionList();
        this.active.set(rows.length ? 0 : -1);
        this.announcer.announce(keysCopy.mentionCount(rows.filter((r) => r.item).length));
      } catch {
        if (ask === this.mentionAsk) this.mentionItems.set([]);
      } finally {
        if (ask === this.mentionAsk) this.mentionLoading.set(false);
      }
    }, MENTION_DEBOUNCE_MS);
  }

  closePopover(refocus = true): void {
    const was = this.popover();
    this.popover.set(null);
    this.active.set(-1);
    this.token = null;
    if (was === 'mention') {
      if (this.mentionTimer) clearTimeout(this.mentionTimer);
      this.mentionTimer = null;
      this.mentionAsk++;
      this.mentionLoading.set(false);
    }
    if (refocus && was && was !== 'palette' && was !== 'mention') this.focus();
  }

  protected onBlur(): void {
    this.focused.set(false);
    this.drafts.saveNow(this.draftKey(), this.draft());
  }

  private persist(): void {
    this.drafts.save(this.draftKey(), this.draft());
  }

  /** The key decision for one keydown; exported through the component for tests. */
  keyAction(e: KeyboardEvent): KeyAction {
    this.kind.key(e);
    this.touchKeyboard.set(this.kind.touch());
    const box = this.field()?.nativeElement;
    const value = box?.value ?? this.text();
    const place = caretPlace(
      value,
      box?.selectionStart ?? value.length,
      box?.selectionEnd ?? value.length,
    );
    const pop = this.popover();
    return composerKeyAction({
      key: e.key,
      code: e.code,
      shiftKey: e.shiftKey,
      ctrlKey: e.ctrlKey,
      metaKey: e.metaKey,
      altKey: e.altKey,
      altGraph: altGraphHeld(e),
      composing: isComposing(e),
      touchKeyboard: this.kind.touch(),
      inComposer: true,
      composerEmpty: this.text().length === 0 && this.refs().length === 0,
      sheetOpen: this.sheets.openCount() > 0,
      editing: this.editing(),
      queueCount: this.session.queue().items.length,
      running: this.session.isRunning(),
      mac: this.mac,
      popover:
        pop === 'palette' || pop === 'mention' ? 'list' : pop || this.expanded() ? 'panel' : null,
      popoverActive: this.active() >= 0,
      stopping: this.session.stopping(),
      escArmedAt: this.escArmedAt,
      now: Date.now(),
      caretOnFirstLine: place.first,
      caretOnLastLine: place.last,
      caretAtEnd: place.atEnd,
      selectionEmpty: (box?.selectionStart ?? 0) === (box?.selectionEnd ?? 0),
      charBeforeCaret: place.before,
      browsingHistory: this.walker?.browsing ?? false,
      ghost: this.ghost() !== null,
      singleKeys: this.statusRef.prefs().singleKeyShortcuts,
      shiftTabMode: this.shiftTabMode(),
    });
  }

  /** The setting "Shift+Tab changes mode" (on unless turned off, spec 5.3). */
  private shiftTabMode(): boolean {
    const p = this.statusRef.prefs() as { shiftTabMode?: boolean };
    return p.shiftTabMode !== false;
  }

  protected onKey(e: KeyboardEvent): void {
    if (this.cancelSwitchOnEscape(e)) return;
    const action = this.keyAction(e);
    if (action !== 'esc_arm' && e.key === 'Escape' && action !== 'none') this.escArmedAt = null;
    if (action === 'none' || action === 'newline') return;
    e.preventDefault();
    e.stopPropagation();
    void this.run(action);
  }

  /**
   * Escape in an empty composer with no answer running and no sheet open
   * cancels your running model switch (CHAT-MODEL-7).
   */
  cancelSwitchOnEscape(e: KeyboardEvent): boolean {
    if (e.key !== 'Escape' || this.text().length || this.session.isRunning()) return false;
    if (this.sheets.openCount() > 0 || this.editing() || this.popover()) return false;
    const sw = this.model.current();
    if (!sw || !sw.mine || !OPEN_PHASES.includes(sw.status)) return false;
    e.preventDefault();
    e.stopPropagation();
    void this.model.cancel(sw.id);
    return true;
  }

  /** Carry out a key action (shared with the view's Escape outside the composer). */
  async run(action: KeyAction): Promise<void> {
    switch (action) {
      case 'send':
        await this.submit();
        return;
      case 'send_now':
        await this.submit(true);
        return;
      case 'insert_newline':
        this.insertAtCaret('\n');
        return;
      case 'newline_backslash':
        this.insertAtCaret('\n', 1);
        return;
      case 'close_popover':
        if (this.popover()) this.closePopover();
        else this.expanded.set(false);
        return;
      case 'close_sheet':
        this.sheets.closeTop();
        return;
      case 'cancel_edit':
        this.cancelEdit.emit();
        return;
      case 'confirm_no':
        return;
      case 'stop':
        // Queued rows stay and are sent next (spec 5.4).
        await this.session.stop('composer');
        return;
      case 'esc_arm':
        this.escArmedAt = Date.now();
        return;
      case 'clear_draft':
        this.escArmedAt = null;
        this.clearDraft();
        return;
      case 'open_rewind':
        this.escArmedAt = null;
        this.openRewind();
        return;
      case 'return_queue':
        await this.session.returnQueue();
        return;
      case 'history_prev':
        this.historyPrev();
        return;
      case 'history_next':
        this.historyNext();
        return;
      case 'history_search':
        this.openHistory();
        return;
      case 'stash':
        this.stash();
        return;
      case 'expand':
        this.toggleExpand();
        return;
      case 'cycle_mode':
        this.cycleMode();
        return;
      case 'shortcut_sheet':
        this.bus.run({ id: 'shortcuts', arg: '' });
        return;
      case 'accept_ghost': {
        const ghost = this.ghost();
        if (!ghost) return;
        this.setText(ghost);
        this.setCaret(ghost.length);
        return;
      }
      case 'list_prev':
      case 'list_next':
      case 'list_first':
      case 'list_last':
      case 'list_page_prev':
      case 'list_page_next':
        this.moveActive(action);
        return;
      case 'list_pick':
        if (this.popover() === 'palette') this.pickPalette(this.active());
        else if (this.popover() === 'mention') this.pickMention(this.active());
        return;
    }
  }

  private moveActive(action: KeyAction): void {
    const n = this.popover() === 'palette' ? this.paletteList().length : this.mentionList().length;
    if (!n) return;
    const i = this.active();
    const page = 5;
    const next =
      action === 'list_prev'
        ? (i - 1 + n) % n
        : action === 'list_next'
          ? (i + 1) % n
          : action === 'list_first'
            ? 0
            : action === 'list_last'
              ? n - 1
              : action === 'list_page_prev'
                ? Math.max(0, i - page)
                : Math.min(n - 1, i + page);
    this.active.set(next);
    queueMicrotask(() =>
      document.getElementById(`${this.id}-list-opt-${next}`)?.scrollIntoView({ block: 'nearest' }),
    );
  }

  /** Put text at the caret, first deleting `back` characters before it. */
  private insertAtCaret(insert: string, back = 0): void {
    const box = this.field()?.nativeElement;
    const value = this.text();
    const start = (box?.selectionStart ?? value.length) - back;
    const end = box?.selectionEnd ?? value.length;
    const next = value.slice(0, Math.max(0, start)) + insert + value.slice(end);
    this.setText(next);
    this.setCaret(Math.max(0, start) + insert.length);
  }

  private setCaret(at: number): void {
    const box = this.field()?.nativeElement;
    if (!box) return;
    box.value = this.text();
    box.setSelectionRange(at, at);
  }

  /** Replace the token at the caret ("/exp" or "@aap") with `insert`. */
  private replaceToken(insert: string): void {
    const tok = this.token;
    const value = this.text();
    if (!tok) return;
    const end = tok.start + 1 + tok.query.length;
    const next = value.slice(0, tok.start) + insert + value.slice(end);
    this.setText(next);
    this.setCaret(tok.start + insert.length);
  }

  protected pickPalette(i: number): void {
    const row = this.paletteList()[i];
    if (!row) return;
    if (row.skill) {
      this.replaceToken('');
      this.closePopover(false);
      this.bus.run({ id: 'skill', arg: '', skill: row.skill as SkillSummary });
      this.focus();
      return;
    }
    const cmd = row.command!;
    if (cmd.argHint) {
      // Commands that take words wait for them: "/mode " then the mode.
      this.replaceToken(`/${cmd.name} `);
      this.closePopover(false);
      this.focus();
      return;
    }
    this.replaceToken('');
    this.closePopover(false);
    this.runCommand(cmd.id, '');
    this.focus();
  }

  protected pickMention(i: number): void {
    const row = this.mentionList()[i];
    if (!row) return;
    if (row.moreOf) {
      this.mentionExpanded.set(row.moreOf);
      this.askMentions(this.mentionQuery(), 20);
      return;
    }
    const m = row.item!;
    const label = m.kind === 'ticker' ? m.id : m.label;
    this.replaceToken(`@${label} `);
    if (!this.refs().some((r) => r.kind === m.kind && r.id === m.id)) {
      this.refs.update((list) => [...list, { kind: m.kind, id: m.id, label }].slice(0, 10));
    }
    this.closePopover(false);
    this.focus();
  }

  private pageItem: PageItem | null = null;

  private addPageItem(item: PageItem): void {
    this.pageItem = item;
    if (this.refs().some((r) => r.kind === item.kind && r.id === item.id)) return;
    this.refs.update((list) => [...list, { ...item }].slice(0, 10));
  }

  private dropPageItem(): void {
    const item = this.pageItem;
    this.pageItem = null;
    if (!item) return;
    this.refs.update((list) => list.filter((r) => !(r.kind === item.kind && r.id === item.id)));
  }

  protected removeRef(r: ContextRefChip): void {
    this.refs.update((list) => list.filter((x) => !(x.kind === r.kind && x.id === r.id)));
    this.focus();
  }

  /** Commands the composer owns; the rest go to the page through the bus. */
  private runCommand(id: CommandRequest['id'], arg: string): void {
    this.bus.run({ id, arg });
  }

  private onCommand(r: CommandRequest): boolean {
    switch (r.id) {
      case 'think': {
        // "off" or "on" sets it (the header chip's remove, CHAT-CONV-23); nothing toggles.
        const want = r.arg.trim().toLowerCase();
        if ((want === 'off' && !this.thinking()) || (want === 'on' && this.thinking())) return true;
        this.toggleThinking();
        return true;
      }
      case 'mode': {
        const want = r.arg.trim().toLowerCase();
        if (want === 'ask' || want === 'auto' || want === 'research') void this.pickMode(want);
        else this.cycleMode();
        return true;
      }
      case 'plan':
        void this.pickMode('research').then((ok) => {
          if (ok && r.arg.trim()) void this.sendText(r.arg.trim(), false);
        });
        return true;
      case 'btw':
        void this.askBtw(r.arg);
        return true;
      case 'history':
        this.openHistory();
        return true;
      case 'rewind':
        this.openRewind();
        return true;
      default:
        return false;
    }
  }

  // ---- history, clear, stash

  private historyPrev(): void {
    if (!this.walker && !this.text() && this.history.hasCleared()) {
      const d = this.history.popCleared();
      if (d) {
        this.restoreDraft(d);
        this.announcer.announce(KEYS_COPY['C-KEY-6']);
        return;
      }
    }
    if (!this.walker) {
      this.history.load();
      void this.history.refresh();
      this.walker = new HistoryWalker(this.history.entries(), this.text());
    }
    const prev = this.walker.prev();
    if (prev === null) return;
    this.setText(prev);
    this.setCaret(0);
  }

  private historyNext(): void {
    if (!this.walker) return;
    const next = this.walker.next();
    if (!this.walker.browsing) this.walker = null;
    this.setText(next);
    this.setCaret(next.length);
  }

  /** Esc Esc with text: the draft goes, and Up brings it back (spec 5.3). */
  clearDraft(): void {
    this.history.pushCleared({ text: this.text(), contextRefs: this.refs() });
    this.text.set('');
    this.refs.set([]);
    this.walker = null;
    this.persist();
    this.setCaret(0);
    this.announcer.announce(KEYS_COPY['C-KEY-2']);
  }

  private restoreDraft(d: SavedDraft): void {
    this.setText(d.text);
    this.refs.set([...d.contextRefs]);
    this.setCaret(d.text.length);
  }

  private stashKey(key = this.draftKey()): string {
    return `stonks.assistant.stash.${key}`;
  }

  private readStash(key: string): SavedDraft | null {
    return readStored(this.stashKey(key), STASH, null, 'session');
  }

  /** Stash the box (text and items), or bring a stash back into an empty box. */
  stash(): void {
    if (this.text() || this.refs().length) {
      const d: SavedDraft = { text: this.text(), contextRefs: this.refs() };
      // Storage full or blocked: the box keeps its text.
      if (!writeStored(this.stashKey(), d, STASH, 'session')) return;
      this.text.set('');
      this.refs.set([]);
      this.persist();
      this.setCaret(0);
      this.stashed.set(true);
      this.announcer.announce(KEYS_COPY['C-KEY-3']);
      return;
    }
    this.restoreStash();
  }

  restoreStash(): void {
    const d = this.readStash(this.draftKey());
    if (!d) return;
    // Storage blocked: the text still comes back.
    removeStored(this.stashKey(), 'session');
    this.stashed.set(false);
    this.restoreDraft(d);
    this.announcer.announce(KEYS_COPY['C-KEY-6']);
    this.focus();
  }

  protected toggleExpand(): void {
    this.expanded.update((x) => !x);
    this.focus();
  }

  openHistory(): void {
    this.history.load();
    void this.history.refresh();
    this.popover.set('history');
  }

  protected takeHistory(text: string, send: boolean): void {
    this.closePopover(false);
    this.setText(text);
    this.setCaret(text.length);
    this.focus();
    if (send) void this.submit(this.session.isRunning());
  }

  // ---- mode

  /** Shift+Tab, Alt+M or the pill: the next mode that is not locked (spec 5.5). */
  cycleMode(): void {
    const now = this.shownMode();
    const next = nextMode(now, this.locks());
    if (!next) {
      this.lockNote.set(this.locks().ask ?? this.locks().auto ?? null);
      if (this.lockNote()) this.announcer.announce(this.lockNote()!);
      return;
    }
    void this.pickMode(next);
  }

  async pickMode(mode: ChatMode): Promise<boolean> {
    const lock = this.locks()[mode];
    if (lock) {
      this.lockNote.set(lock);
      this.announcer.announce(lock);
      return false;
    }
    this.lockNote.set(null);
    const ok = await this.session.setMode(mode);
    if (ok) this.announcer.announce(keysCopy.mode(modeLabel(mode)));
    return ok;
  }

  // ---- btw and rewind

  private async askBtw(question: string): Promise<void> {
    const q = question.trim();
    if (!q) {
      this.setText('/btw ');
      this.setCaret(5);
      this.focus();
      return;
    }
    this.btwQuestion.set(q);
    this.btwState.set({ kind: 'asking' });
    this.popover.set('btw');
    for (;;) {
      const r = await this.session.btw(q);
      if (this.popover() !== 'btw' || this.btwQuestion() !== q) return;
      if ('waiting' in r) {
        this.btwState.set({ kind: 'waiting' });
        await new Promise((res) => setTimeout(res, 3000));
        if (this.popover() !== 'btw') return;
        continue;
      }
      this.btwState.set(
        'text' in r ? { kind: 'answer', text: r.text } : { kind: 'error', text: r.error },
      );
      return;
    }
  }

  protected readonly rewindRows = computed<RewindRow[]>(() =>
    this.session
      .messages()
      .filter((m) => m.role === 'user' && m.id !== null && !m.local)
      .map((m) => ({ id: m.id!, text: m.text, createdAt: m.createdAt })),
  );

  protected readonly impactFor = async (messageId: number) =>
    (await this.session.branchImpact(messageId)).writes as readonly { summary: string }[];

  openRewind(): void {
    this.rewindOpen.set(true);
  }

  protected closeRewind(): void {
    this.rewindOpen.set(false);
    this.focus();
  }

  protected async onRewind(a: RewindAction): Promise<void> {
    this.rewindOpen.set(false);
    if (a.kind === 'restore') {
      this.rewindEdit.emit({ messageId: a.messageId, text: a.text });
      return;
    }
    const range =
      a.kind === 'summarize_from' ? { fromMessageId: a.messageId } : { uptoMessageId: a.messageId };
    await this.session.summarizeRange(a.note ? { ...range, note: a.note } : range);
    this.focus();
  }

  protected onPaste(e: ClipboardEvent): void {
    // A pasted screenshot or copied file becomes a chip (CHAT-CONV-5, CHAT-PHONE-9).
    const files = [...(e.clipboardData?.files ?? [])];
    if (files.length) {
      e.preventDefault();
      // A pasted picture has no name of its own: it is "Image 1", "Image 2" (C-KEY-5).
      const named = files.map((f) => {
        if (!f.type.startsWith('image/') || !/^image\.\w+$/i.test(f.name)) return f;
        const ext = f.name.split('.').pop() ?? 'png';
        return new File([f], `${keysCopy.image(++this.imageCount)}.${ext}`, { type: f.type });
      });
      this.attachments.addFiles(this.draftKey(), named);
      return;
    }
    const text = e.clipboardData?.getData('text/plain') ?? '';
    if (text.length <= PASTE_TO_FILE_CHARS) return;
    e.preventDefault();
    this.attachments.addText(this.draftKey(), t('Pasted text.txt'), text);
  }

  protected onDragOver(e: DragEvent): void {
    if (!e.dataTransfer || ![...(e.dataTransfer.types ?? [])].includes('Files')) return;
    e.preventDefault();
  }

  protected onDrop(e: DragEvent): void {
    const files = [...(e.dataTransfer?.files ?? [])];
    if (!files.length) return;
    e.preventDefault();
    this.attachments.addFiles(this.draftKey(), files);
  }

  protected toggleThinking(): void {
    const block = this.thinkingBlock();
    if (block) {
      this.thinkingSaid.set(block);
      this.announcer.announce(block);
      return;
    }
    const on = !this.thinking();
    // CHAT-THINK-3: what Thinking costs on this model, from its recent answers.
    const m = this.chatModel();
    const note = on
      ? m?.thinkingFirstAnswerS != null
        ? MODEL_COPY.thinkingSlower(m.thinkingFirstAnswerS, m.label)
        : MODEL_COPY.thinkingNoHistory
      : null;
    this.thinkingSaid.set(note);
    if (note) this.announcer.announce(note);
    void this.session.setThinking(on);
  }

  /** The Send / Queue / Stop button. */
  async primary(): Promise<void> {
    const v = this.view();
    if (v.mode === 'stop') {
      if (this.session.stopping()) return;
      if (Date.now() - this.stopSince < STOP_GUARD_MS) return;
      await this.session.stop('composer');
      return;
    }
    await this.submit();
  }

  /**
   * Send or queue what is in the box. Refused with its reason when disabled
   * (CHAT-CONV-22). A whole "/command" runs instead of sending; an unknown
   * "/word" alone says so and is not sent (spec 5.7). `now` delivers into
   * the running answer (Ctrl+Enter, spec 5.3).
   */
  async submit(now = false): Promise<boolean> {
    const v = this.view();
    if (v.mode === 'stop') return false;
    const raw = this.text().trim();
    const cmd = parseCommand(raw);
    if (cmd) {
      const known = findCommand(cmd.name);
      if (known) {
        this.text.set('');
        this.persist();
        this.closePopover(false);
        this.runCommand(known.id, cmd.arg);
        return true;
      }
      const skill = (this.skillStore?.skills() ?? []).find(
        (s) => s.name.toLowerCase() === cmd.name.toLowerCase(),
      );
      if (skill) {
        this.bus.run({ id: 'skill', arg: cmd.arg, skill });
        if (!cmd.arg) {
          this.setText('');
          return true;
        }
        this.text.set(cmd.arg);
      } else if (!cmd.arg) {
        this.sendNote.set(keysCopy.cmdUnknown(`/${cmd.name}`));
        this.announcer.announce(keysCopy.cmdUnknown(`/${cmd.name}`));
        return false;
      }
    }
    return this.sendText(this.text().trim(), now);
  }

  private async sendText(raw: string, now: boolean): Promise<boolean> {
    const v = this.view();
    if (v.disabled && !(this.refs().length && v.reason === COPY['C-SEND-1'])) {
      if (v.reason === COPY['C-SEND-1']) this.triedEmpty.set(true);
      if (v.reason) this.announcer.announce(v.reason);
      return false;
    }
    const clean = stripInvisible(raw);
    const text = clean.text;
    const kind = secretKind(text);
    if (kind && this.confirm) {
      const ok = await this.confirm.confirm({
        title: t('Send this?'),
        message: COPY['C-WARN-1'](t(kind)),
        confirmLabel: t('Send anyway'),
        cancelLabel: t('Edit message'),
        tone: 'danger',
      });
      if (!ok) {
        this.focus();
        return false;
      }
    }
    const attachmentIds = [...this.attachments.takeReady(this.draftKey())];
    const contextRefs = [...this.refs()];
    this.thinkingSaid.set(null);
    this.text.set('');
    this.refs.set([]);
    this.walker = null;
    this.closePopover(false);
    this.drafts.clear(this.draftKey());
    this.history.record(text, this.conversationId());
    this.sent.emit();
    this.focus();
    if (clean.removed) {
      const note = keysCopy.invisible(clean.removed);
      this.sendNote.set(note);
      this.announcer.announce(note);
    }
    const out = { text, attachmentIds, contextRefs };
    // The session says "Message queued" or "Sent now" once (CHAT-A11Y-5).
    if (now && this.session.isRunning()) await this.session.sendNow(out);
    else await this.session.send(out);
    return true;
  }
}
