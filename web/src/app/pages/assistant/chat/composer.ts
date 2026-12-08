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

import { ConfirmService } from '../../../core/confirm/confirm.service';
import {
  ANNOUNCER,
  ATTACHMENTS_PORT,
  MODEL_PORT,
  OPEN_PHASES,
  SHEET_STACK,
  SKILL_PORT,
  STATUS_PORT,
} from '../contracts';
import { ChatSession } from './chat-session';
import { type KeyAction, KeyboardKind, composerKeyAction, isComposing } from './composer-keys';
import { COPY } from './copy';
import { DraftStore } from './draft-store';
import { MODEL_COPY } from './model-copy';
import { ModelPicker } from './model-picker';
import { secretKind } from './secret-scan';
import { MAX_QUEUE } from './queue-panel';
import { MAX_CHARS, sendView } from './send-reason';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';

/** A paste longer than this becomes a text attachment (CHAT-CONV-6). */
export const PASTE_TO_FILE_CHARS = MAX_CHARS;
/** Stop ignores taps this long after the button turned into Stop (CHAT-CONV-3). */
export const STOP_GUARD_MS = 400;

/**
 * The message box (spec 9.6, 9.7). Enter sends, Shift+Enter is a newline,
 * Send turns into Queue while a turn runs and into Stop when empty. Escape and
 * Up follow composerKeyAction. Drafts persist per chat (CHAT-CONV-4).
 */
@Component({
  imports: [ModelPicker, TranslatePipe],
  selector: 'app-composer',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <!-- Files dropped anywhere on the box become chips (CHAT-CONV-5); the attach menu is the keyboard path. -->
    <div
      class="box"
      [class.over]="view().over"
      [class.focus]="focused()"
      (dragover)="onDragOver($event)"
      (drop)="onDrop($event)"
    >
      <ng-content select="[stkComposerTray]" />
      <label class="visually-hidden" [for]="id">{{ 'Message' | t }}</label>
      <textarea
        #field
        class="field"
        [id]="id"
        rows="1"
        dir="auto"
        [attr.enterkeyhint]="touchKeyboard() ? 'enter' : 'send'"
        autocomplete="off"
        [attr.aria-describedby]="id + '-why'"
        [placeholder]="placeholder"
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
    <p class="why" [id]="id + '-why'" [class.hidden]="!whyShown()">{{ whyText() }}</p>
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
    .box.focus {
      border-color: var(--accent);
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
        font-size: 16px;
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
  private readonly status = inject(STATUS_PORT);
  private readonly model = inject(MODEL_PORT);
  private readonly skills = inject(SKILL_PORT);
  private readonly sheets = inject(SHEET_STACK);
  private readonly announcer = inject(ANNOUNCER);
  private readonly drafts = inject(DraftStore);
  private readonly confirm = inject(ConfirmService, { optional: true });
  private readonly field = viewChild<ElementRef<HTMLTextAreaElement>>('field');

  protected readonly id = `composer-${Math.random().toString(36).slice(2, 8)}`;
  protected readonly placeholder = COPY['C-SEND-13'];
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
    return models.length ? models.some((m) => m.supportsThinking) : this.status.thinkingAvailable();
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
      block: this.status.sendBlock(),
      running: this.session.isRunning(),
      otherChatRunning: this.otherChatRunning(),
      queueFull: this.session.queue().items.length >= MAX_QUEUE,
      now: this.session.now(),
      timeZone: this.status.prefs().timeZone,
      locale: this.status.prefs().locale,
    }),
  );
  /** The button's mode alone, so effects on it run only when it changes. */
  private readonly mode = computed(() => this.view().mode);
  protected readonly whyText = computed(() => {
    if (this.editBlocked() && this.session.isRunning()) return COPY['C-EDIT-3'];
    return this.view().reason ?? this.view().note ?? '';
  });
  /** An empty box keeps its reason for screen readers only, until a send is tried. */
  protected readonly whyShown = computed(() => {
    const t = this.whyText();
    if (!t) return false;
    return t !== COPY['C-SEND-1'] || this.triedEmpty();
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
        this.text.set([r.text, this.text()].filter(Boolean).join('\n\n'));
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
    const onHide = () => this.drafts.saveNow(this.draftKey(), this.draft());
    if (typeof window !== 'undefined') window.addEventListener('pagehide', onHide);
    inject(DestroyRef).onDestroy(() => {
      if (guardTimer) clearTimeout(guardTimer);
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
    this.text.set((e.target as HTMLTextAreaElement).value);
    this.triedEmpty.set(false);
    this.editBlocked.set(false);
    if (this.session.isRunning()) this.typedDuringTurn.set(true);
    this.persist();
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
    return composerKeyAction({
      key: e.key,
      shiftKey: e.shiftKey,
      ctrlKey: e.ctrlKey,
      metaKey: e.metaKey,
      altKey: e.altKey,
      composing: isComposing(e),
      touchKeyboard: this.kind.touch(),
      inComposer: true,
      composerEmpty: this.text().length === 0,
      sheetOpen: this.sheets.openCount() > 0,
      editing: this.editing(),
      queueCount: this.session.queue().items.length,
      running: this.session.isRunning(),
    });
  }

  protected onKey(e: KeyboardEvent): void {
    if (this.cancelSwitchOnEscape(e)) return;
    const action = this.keyAction(e);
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
    if (this.sheets.openCount() > 0 || this.editing()) return false;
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
      case 'close_sheet':
        this.sheets.closeTop();
        return;
      case 'cancel_edit':
        this.cancelEdit.emit();
        return;
      case 'return_queue':
        await this.session.returnQueue();
        return;
      case 'stop':
        await this.session.stop('composer');
        return;
      case 'edit_last_queued':
        this.editLastQueued.emit();
        return;
      case 'edit_last_message':
        this.editLast.emit();
        return;
      case 'announce_edit_blocked':
        this.editBlocked.set(true);
        this.announcer.announce(COPY['C-EDIT-3']);
        return;
      case 'skill_menu':
        this.skills.openMenu(this.conversationId(), '');
        return;
    }
  }

  protected onPaste(e: ClipboardEvent): void {
    // A pasted screenshot or copied file becomes a chip (CHAT-CONV-5, CHAT-PHONE-9).
    const files = [...(e.clipboardData?.files ?? [])];
    if (files.length) {
      e.preventDefault();
      this.attachments.addFiles(this.draftKey(), files);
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

  /** Send or queue what is in the box. Refused with its reason when disabled (CHAT-CONV-22). */
  async submit(): Promise<boolean> {
    const v = this.view();
    if (v.mode === 'stop') return false;
    if (v.disabled) {
      if (v.reason === COPY['C-SEND-1']) this.triedEmpty.set(true);
      if (v.reason) this.announcer.announce(v.reason);
      return false;
    }
    const text = this.text().trim();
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
    this.thinkingSaid.set(null);
    this.text.set('');
    this.drafts.clear(this.draftKey());
    this.sent.emit();
    this.focus();
    // The session says "Message queued" once (CHAT-A11Y-5).
    await this.session.send({ text, attachmentIds, contextRefs: [] });
    return true;
  }
}
