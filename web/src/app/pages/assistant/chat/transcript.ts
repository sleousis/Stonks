import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  model,
  output,
  signal,
  untracked,
  viewChildren,
} from '@angular/core';
import { Router } from '@angular/router';

import type { Figure } from '../../../api/assistant-events';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { ANNOUNCER, type AttachmentRef, MODEL_PORT, STATUS_PORT } from '../contracts';
import { ChatSession } from './chat-session';
import { type ChatMessage, type VersionInfo, versionOf } from './chat-state';
import { COPY } from './copy';
import type { EndingAction } from './ending-line';
import { FollowUpChips } from './follow-up-chips';
import type { FeedbackChoice, MessageAction, OtherModel } from './message-actions';
import { MessageAnswer } from './message-answer';
import { ReturnLines } from './return-lines';
import { StatusLine } from './status-line';
import { UserMessage } from './user-message';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';
import { personZone } from '../../../core/format/format';

/**
 * The address that opens a chat scrolled to one message (CHAT-MSG-15): the
 * same ?m= a search hit uses, made absolute against the app's base.
 */
export function messageLink(conversationId: string, messageId: number): string {
  const path = `assistant/${encodeURIComponent(conversationId)}?m=${messageId}`;
  return new URL(path, document.baseURI).href;
}

/**
 * Alt+Up and Alt+Down move between messages (CHAT-KEY-10). Returns the index
 * to focus, or null.
 */
export function stepMessage(current: number, count: number, key: string): number | null {
  if (!count) return null;
  if (key === 'ArrowUp') return current < 0 ? count - 1 : Math.max(0, current - 1);
  if (key === 'ArrowDown') return current < 0 ? null : Math.min(count - 1, current + 1);
  return null;
}

function isPlainEnter(e: KeyboardEvent): boolean {
  return e.key === 'Enter' && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey;
}

/**
 * Where Enter on a focused message lands (CHAT-KEY-10): the first action of an
 * answer (Copy), or a question's Edit (focusable even while an answer runs,
 * where it says why it waits), else its first button. Null when the message
 * has no action yet.
 */
export function messageActionEntry(message: HTMLElement): HTMLElement | null {
  const copy = [
    ...message.querySelectorAll<HTMLButtonElement>('app-message-actions [role="group"] button'),
  ].find((b) => !b.disabled);
  return (
    copy ??
    message.querySelector<HTMLElement>('button[data-action="edit"]') ??
    message.querySelector<HTMLElement>('button:not([disabled])')
  );
}

/**
 * The transcript (spec 9.3, CHAT-A11Y-1, CHAT-A11Y-13, CHAT-STATE-5): a
 * role="log" region with aria-live off (announcements go through the one
 * status region), messages each starting with a hidden heading, older pages
 * loaded from the top with an inline Retry. Off-screen messages skip layout
 * (content-visibility), so long chats stay fast (CHAT-PERF-10).
 */
@Component({
  selector: 'app-transcript',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, FollowUpChips, MessageAnswer, ReturnLines, StatusLine, UserMessage],
  host: { '(keydown)': 'onKey($event)' },
  template: `
    <div
      class="log"
      role="log"
      aria-live="off"
      [attr.aria-label]="'Conversation' | t"
      aria-relevant="additions"
    >
      @if (session.hasMore() || session.loadingOlder() || session.olderError()) {
        <div class="older">
          @if (session.olderError(); as e) {
            <p class="err">{{ e }}</p>
            <button type="button" class="ghost" (click)="loadOlder()">{{ 'Retry' | t }}</button>
          } @else if (session.loadingOlder()) {
            <p class="muted">{{ 'Loading earlier messages' | t }}</p>
          } @else {
            <button type="button" class="ghost" (click)="loadOlder()">
              {{ 'Load earlier messages' | t }}
            </button>
          }
        </div>
      }
      @if (returnAtTop()) {
        <app-return-lines [away]="session.away()" [timeZone]="timeZone()" />
      }
      @for (m of messages(); track m.key; let i = $index) {
        <article
          class="msg"
          [attr.data-role]="m.role"
          [attr.data-key]="m.key"
          [attr.data-message-id]="m.id"
          tabindex="-1"
        >
          @if (m.role === 'user') {
            <app-user-message
              [message]="m"
              [versions]="versionFor(m)"
              [editing]="editingId() !== null && editingId() === m.id"
              [editText]="editingId() === m.id ? reopenText() : null"
              [running]="running()"
              [busy]="busy"
              [timeZone]="timeZone()"
              (startEdit)="startEdit(m)"
              (cancelEdit)="cancelEdit()"
              (submitEdit)="submitEdit(m, $event)"
              (switchVersion)="switchVersion($event)"
              (retrySend)="retrySend(m)"
              (editFailed)="editFailed(m)"
              (cancelHeld)="cancelHeld(m)"
              [earlier]="m.key !== latestUserKey()"
              [link]="linkTo(m)"
              (includeAgain)="includeAgain($event)"
            />
          } @else {
            <app-message-answer
              [message]="m"
              [tools]="state().tools"
              [orders]="state().orders"
              [running]="running()"
              [live]="m.key === liveKey()"
              [watched]="m.runId !== null && m.runId === watchedRunId()"
              [timeZone]="timeZone()"
              [isAdmin]="status.isAdmin()"
              [maxSteps]="status.maxSteps()"
              [fetchFull]="fetchFull"
              [versions]="versionFor(m)"
              (switchVersion)="switchVersion($event)"
              (versionBlocked)="announceBlocked()"
              (endingAct)="ending(m, $event)"
              [otherModels]="otherModels()"
              [link]="linkTo(m)"
              [canJournal]="canJournal()"
              (act)="action(m, $event)"
              (regenerateWith)="action(m, 'regenerate', $event)"
              (feedback)="feedback(m, $event)"
              (discardOrder)="discardOrder.emit($event)"
              (recheckOrder)="recheckOrder.emit($event)"
              (undo)="undo.emit($event)"
              (showStep)="showStep($event)"
              (compute)="computeFigure($event)"
              (openLink)="openLink($event)"
            />
            @if (m.key === followUpKey() && m.followUps?.length) {
              <!-- Only under the newest finished answer. A tap fills the composer (CHAT-CONV-17). -->
              <app-follow-up-chips [items]="m.followUps ?? []" (pick)="session.suggest($event)" />
            }
          }
        </article>
        @if (m.id !== null && m.id === returnAfter()) {
          <app-return-lines [away]="session.away()" [timeZone]="timeZone()" />
        }
      }
      @if (orphanLine()) {
        <!-- Sending, or a run whose answer has not started: the line still shows (CHAT-STREAM-4). -->
        <app-status-line />
      }
    </div>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .log {
      min-width: 0;
    }
    .msg {
      content-visibility: auto;
      contain-intrinsic-size: auto 120px;
      min-width: 0;
    }
    .msg:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 4px;
      border-radius: var(--r-tag);
    }
    .msg:last-child {
      content-visibility: visible;
    }
    .older {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: center;
      gap: var(--space-2);
      min-height: 44px;
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .older p {
      margin: 0;
    }
    .err {
      color: var(--down);
    }
    .ghost {
      min-height: 32px;
      padding: 0 var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      font-size: var(--text-sm);
      cursor: pointer;
    }
    .ghost:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .ghost {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class Transcript {
  protected readonly session = inject(ChatSession);
  protected readonly status = inject(STATUS_PORT);
  /** Save to journal under answers: a trader or an admin (CHAT-MSG-10). */
  protected readonly canJournal = computed(() => this.status.canWriteJournal?.() ?? false);
  private readonly model = inject(MODEL_PORT);
  private readonly announcer = inject(ANNOUNCER);
  private readonly confirm = inject(ConfirmService, { optional: true });
  private readonly router = inject(Router, { optional: true });
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  private readonly answers = viewChildren(MessageAnswer);
  /** Text an edit reopens with after it could not be sent (CHAT-CONV-19). */
  protected readonly reopenText = signal<string | null>(null);

  readonly timeZone = input(personZone());
  /** The user message open for editing. */
  readonly editingId = model<number | null>(null);
  readonly discardOrder = output<string>();
  readonly recheckOrder = output<string>();
  readonly undo = output<string>();
  /** An edit closed or was sent: focus goes back to the composer (CHAT-A11Y-4). */
  readonly focusComposer = output<void>();

  protected busy = false;
  protected readonly state = this.session.state;
  protected readonly messages = this.session.messages;
  protected readonly versions = this.session.versions;
  protected readonly running = this.session.isRunning;
  protected readonly fetchFull = (id: string) => this.session.toolResult(id);
  /**
   * Installed models other than the chat's own, for Answer again with
   * (CHAT-MSG-9). None while an admin keeps every chat on one model.
   */
  protected readonly otherModels = computed<readonly OtherModel[]>(() => {
    if (this.model.lockToDefault()) return [];
    const own = this.session.modelId() ?? this.model.defaultId();
    return this.model
      .models()
      .filter((m) => m.id !== own && m.state !== 'not_installed' && m.state !== 'load_failed')
      .map((m) => ({ id: m.id, label: m.label }));
  });
  /** The running answer's key: the live line sits at its tail (spec 4.2). */
  protected readonly liveKey = computed(() => {
    const s = this.state();
    if (!s.run) return null;
    const key = s.run.answerKey;
    return s.messages.some((m) => m.key === key) ? key : null;
  });
  protected readonly watchedRunId = computed(() => this.state().watchedRunId);
  /** The last message you saw: the return lines sit after it (CHAT-FAIL-25). */
  protected readonly returnAfter = computed(() => {
    const away = this.session.away();
    const id = away?.afterMessageId ?? null;
    return id !== null && this.messages().some((m) => m.id === id) ? id : null;
  });
  /** You left before the first message shown: the lines go first. */
  protected readonly returnAtTop = computed(
    () => !!this.session.away()?.items?.length && this.returnAfter() === null,
  );
  /** Sending, or running with no answer yet: the line shows at the end of the log. */
  protected readonly orphanLine = computed(() => {
    const s = this.state();
    if (s.run) return this.liveKey() === null;
    return s.messages.some((m) => m.local === 'sending');
  });
  /** Your newest message, sent or not: the only one whose images the model sees (CHAT-ATT-12). */
  protected readonly latestUserKey = computed(
    () => [...this.messages()].reverse().find((m) => m.role === 'user')?.key ?? null,
  );
  /** The newest answer, once it finished and nothing was sent after it: its chips show. */
  protected readonly followUpKey = computed(() => {
    if (this.running()) return null;
    const last = this.messages().at(-1);
    return last?.role === 'assistant' && !last.streaming && last.ending === 'answered'
      ? last.key
      : null;
  });
  private readonly lastUser = computed(
    () => [...this.messages()].reverse().find((m) => m.role === 'user' && m.id !== null) ?? null,
  );

  constructor() {
    // An edit that was not sent opens again in place with its text (CHAT-CONV-19).
    effect(() => {
      const r = this.session.reopenEdit();
      if (!r) return;
      untracked(() => {
        this.session.reopenEdit.set(null);
        this.reopenText.set(r.text);
        this.editingId.set(r.messageId);
      });
    });
    effect(() => {
      if (this.editingId() === null) untracked(() => this.reopenText.set(null));
    });
  }

  protected versionFor(m: ChatMessage): VersionInfo | null {
    return versionOf(m, this.versions());
  }

  protected announceBlocked(): void {
    this.announcer.announce(COPY['C-EDIT-3']);
  }

  async loadOlder(): Promise<void> {
    await this.session.loadOlder();
  }

  /** Open a sent message for editing; while a turn runs say why not (CHAT-QUEUE-15). */
  startEdit(m: ChatMessage): void {
    if (this.running()) {
      this.announcer.announce(COPY['C-EDIT-3']);
      return;
    }
    this.editingId.set(m.id);
    this.announcer.announce(COPY['C-A11Y-17']);
  }

  /** Include again: the files go back in the composer for the next message (CHAT-ATT-12). */
  includeAgain(refs: readonly AttachmentRef[]): void {
    this.session.includeAgain(refs);
    this.focusComposer.emit();
  }

  /** Up in an empty composer: edit your last message (CHAT-QUEUE-5). */
  editLast(): void {
    const m = this.lastUser();
    if (m) this.startEdit(m);
  }

  cancelEdit(): void {
    if (this.editingId() === null) return;
    this.editingId.set(null);
    this.announcer.announce(COPY['C-A11Y-18']);
    this.focusComposer.emit();
  }

  /**
   * Send an edit as a new branch (CHAT-QUEUE-6). Pending suggested orders made
   * after that point are withdrawn only after a confirm (C-ORD-11); changes
   * already made stay and are said so (C-CONF-6).
   */
  async submitEdit(m: ChatMessage, text: string): Promise<void> {
    if (m.id === null || this.busy) return;
    this.busy = true;
    try {
      const impact = await this.session.branchImpact(m.id);
      const pending = impact.pendingOrders ?? [];
      const writes = impact.writes ?? [];
      const approved = impact.approvedOrders ?? [];
      if ((pending.length || writes.length || approved.length) && this.confirm) {
        const lines: string[] = [];
        if (pending.length) lines.push(COPY['C-ORD-11'](pending.length));
        if (approved.length) lines.push(COPY['C-ORD-16']);
        if (writes.length) lines.push(COPY['C-CONF-6'](writes.length));
        const ok = await this.confirm.confirm({
          title: pending.length ? COPY['C-ORD-11'](pending.length) : t('Answer again from here?'),
          message: lines.join(' '),
          confirmLabel: pending.length ? COPY['C-ORD-11-confirm'] : COPY['C-EDIT-1-send'],
          cancelLabel: pending.length ? COPY['C-ORD-11-keep'] : COPY['C-EDIT-5'],
        });
        if (!ok) return;
      }
      this.editingId.set(null);
      this.focusComposer.emit();
      await this.session.send({
        text,
        attachmentIds: m.attachmentIds,
        contextRefs: m.contextRefs,
        editOf: m.id,
        parentId: m.parentId,
        withdrawDraftIds: pending
          .map((o: { draftId?: string; draft_id?: string }) => o.draftId ?? o.draft_id ?? '')
          .filter(Boolean),
      });
    } finally {
      this.busy = false;
    }
  }

  async switchVersion(messageId: number): Promise<void> {
    if (this.running()) {
      this.announcer.announce(COPY['C-EDIT-3']);
      return;
    }
    // Which arrow was used: focus returns to the same one on the new sibling (CHAT-A11Y-4).
    const from = Object.values(this.versions()).find((v) => v.siblingIds.includes(messageId));
    const step = from && from.siblingIds.indexOf(messageId) < from.index - 1 ? 'prev' : 'next';
    const ok = await this.session.switchVersion(messageId);
    if (ok) {
      const v = this.versions()[messageId];
      if (v) this.announcer.announce(COPY['C-A11Y-12'](v.index, v.count));
      afterNextRender(() => this.focusArrow(messageId, step), { injector: this.injector });
    }
  }

  private focusArrow(messageId: number, step: 'prev' | 'next'): void {
    const group = this.host.nativeElement.querySelector<HTMLElement>(
      `[data-version-of="${messageId}"]`,
    );
    if (!group) return;
    const same = group.querySelector<HTMLButtonElement>(`[data-step="${step}"]`);
    const other = group.querySelector<HTMLButtonElement>(
      `[data-step="${step === 'prev' ? 'next' : 'prev'}"]`,
    );
    (same && !same.disabled ? same : other)?.focus();
  }

  protected retrySend(m: ChatMessage): void {
    if (m.clientMessageId) void this.session.retrySend(m.clientMessageId);
  }

  /** The session hands the text back to the composer once (CHAT-CONV-19). */
  protected editFailed(m: ChatMessage): void {
    if (!m.clientMessageId) return;
    this.session.editFailed(m.clientMessageId);
  }

  protected cancelHeld(m: ChatMessage): void {
    if (m.clientMessageId) this.session.cancelHeld(m.clientMessageId);
  }

  protected async ending(m: ChatMessage, a: Exclude<EndingAction, null>): Promise<void> {
    switch (a) {
      case 'retry':
        await this.session.retryTurn(m);
        return;
      case 'continue':
        await this.session.continueTurn(m);
        return;
      case 'keep_going':
        await this.session.keepGoing(m);
        return;
    }
  }

  /** A link that opens this chat scrolled to the message (CHAT-MSG-15). */
  protected linkTo(m: ChatMessage): string | null {
    const id = this.state().conversationId;
    if (m.id === null || !id) return null;
    return messageLink(id, m.id);
  }

  protected async action(m: ChatMessage, a: MessageAction, model?: string): Promise<void> {
    if (a === 'regenerate') {
      if (this.running()) {
        this.announcer.announce(COPY['C-EDIT-3']);
        return;
      }
      // The server lists the open drafts this answer replaces (pending or
      // needing a recheck); it refuses a regenerate that leaves one out
      // (CHAT-QUEUE-13).
      const drafts = m.id === null ? [] : await this.openDrafts(m.id);
      if (drafts.length && this.confirm) {
        const ok = await this.confirm.confirm({
          title: COPY['C-ORD-11'](drafts.length),
          message: COPY['C-ORD-11'](drafts.length),
          confirmLabel: COPY['C-ORD-11-confirm'],
          cancelLabel: COPY['C-ORD-11-keep'],
        });
        if (!ok) return;
      }
      await this.session.regenerate(m, drafts, model);
    } else if (a === 'branch' && m.id !== null) {
      const id = await this.session.branchToNew(m.id);
      if (id) void this.router?.navigate(['/assistant', id]);
    }
  }

  /** The open drafts after this message, as the server lists them. */
  private async openDrafts(messageId: number): Promise<string[]> {
    const impact = await this.session.branchImpact(messageId);
    return (impact.pendingOrders ?? [])
      .map((o: { draftId?: string; draft_id?: string }) => o.draftId ?? o.draft_id ?? '')
      .filter(Boolean);
  }

  protected feedback(m: ChatMessage, f: FeedbackChoice): void {
    if (m.id !== null) void this.session.feedback(m.id, f.rating, f.note, f.share ?? false);
  }

  /** "Compute it": ask the assistant to work the figure out from Stonks data (CHAT-GRND-15). */
  protected computeFigure(f: Figure): void {
    void this.session.send({
      text: COPY['C-GRND-18'](f.text),
      attachmentIds: [],
      contextRefs: [],
    });
  }

  /** "See why" on a data-quality mark: the page that shows the reason (CHAT-GRND-17). */
  protected openLink(link: string): void {
    if (link.startsWith('/')) void this.router?.navigateByUrl(link);
  }

  /** Open the card of a tool call, unfolding what hides it, and go to it. */
  protected showStep(toolCallId: string): void {
    for (const answer of this.answers()) answer.reveal(toolCallId);
    afterNextRender(() => this.openCard(toolCallId), { injector: this.injector });
  }

  private openCard(toolCallId: string): void {
    const el = this.host.nativeElement.querySelector<HTMLElement>(
      `button[data-tool-call="${CSS.escape(toolCallId)}"]`,
    );
    if (el?.getAttribute('aria-expanded') === 'false') el.click();
    el?.scrollIntoView({ block: 'center' });
    el?.focus();
  }

  /**
   * Alt+Up / Alt+Down between messages, and Enter on a focused message opens
   * its actions (CHAT-KEY-10).
   */
  protected onKey(e: KeyboardEvent): void {
    if (e.isComposing) return;
    const target = e.target instanceof HTMLElement ? e.target : null;
    if (isPlainEnter(e) && target?.matches('article.msg')) {
      const entry = messageActionEntry(target);
      if (!entry) return;
      e.preventDefault();
      entry.focus();
      return;
    }
    if (!e.altKey || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return;
    const items = Array.from(this.host.nativeElement.querySelectorAll<HTMLElement>('article.msg'));
    const current = items.findIndex((el) => el.contains(document.activeElement));
    const next = stepMessage(current, items.length, e.key);
    if (next === null) return;
    e.preventDefault();
    items[next].focus();
  }
}
