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
  output,
  signal,
  untracked,
} from '@angular/core';

import type { ChatMessage, VersionInfo } from './chat-state';
import { COPY } from './copy';
import { COPY as SHELL_COPY } from '../shell/copy';
import { ANNOUNCER, type AttachmentRef } from '../contracts';
import { copyText } from '../../../shared/ui/copy-button';
import { MODEL_COPY } from './model-copy';
import { EditInPlace } from './edit-in-place';
import { MessageTime, shortTime } from './message-time';
import { VersionNav } from './version-nav';
import { LongPress } from './long-press';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';
import { personZone } from '../../../core/format/format';
import { ConnectivityService } from '../../../core/pwa/connectivity.service';

export const COLLAPSE_LINES = 12;

/** A message over 12 lines (or about 12 lines of wrapped text) collapses. */
export function isLong(text: string): boolean {
  return text.split(/\r?\n/).length > COLLAPSE_LINES || text.length > COLLAPSE_LINES * 90;
}

/** The line under one of your messages that has not been sent yet. */
export function localLine(m: ChatMessage): string | null {
  switch (m.local) {
    case 'failed':
      return COPY['C-SEND-10'];
    case 'held_uploads':
      return COPY['C-SEND-9'];
    case 'held_offline':
      return COPY['C-SEND-11'];
    case 'held_model':
      return MODEL_COPY.sendsWhenReady(m.heldFor ?? t('the model'));
    default:
      return null;
  }
}

/**
 * One of your messages (CHAT-MSG-7, CHAT-QUEUE-6): text as written, time,
 * version arrows after an edit, Edit, and Copy link (CHAT-MSG-15). Clicking the message edits it in
 * place with a mouse; while a turn runs editing waits and says so beside the
 * message (C-EDIT-3, CHAT-QUEUE-15). More opens Copy and Edit as a sheet,
 * and a long press on the message opens the same sheet (CHAT-PHONE-8,
 * CHAT-PHONE-13).
 */
@Component({
  selector: 'app-user-message',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, EditInPlace, MessageTime, VersionNav, LongPress],
  template: `
    @let m = message();
    <h3 class="visually-hidden">{{ 'You said, {time}' | t: { time: when() } }}</h3>
    @if (editing()) {
      <app-edit-in-place
        [initial]="editText() ?? m.text"
        [busy]="busy()"
        (sendEdit)="submitEdit.emit($event)"
        (cancelEdit)="cancelEdit.emit()"
      />
    } @else {
      <!-- A mouse shortcut only: the Edit button below is the keyboard and screen reader path, so the bubble is not a second tab stop (WCAG 2.4.3). -->
      <!-- eslint-disable-next-line @angular-eslint/template/click-events-have-key-events, @angular-eslint/template/interactive-supports-focus -->
      <div
        class="bubble"
        dir="auto"
        [class.local]="m.local !== null"
        [class.failed]="m.local === 'failed'"
        [class.clamped]="long() && !expanded()"
        (click)="onBubbleClick()"
        (appLongPress)="openSheet(true)"
      >
        {{ m.text }}
        @if (m.attachmentIds.length) {
          <span class="att">{{ attachments() }}</span>
        }
      </div>
      @if (m.contextRefs.length) {
        <ul class="refs" [attr.aria-label]="'Named in this message' | t">
          @for (r of m.contextRefs; track r.kind + '/' + r.id) {
            <li class="ref" [class.gone]="r.gone">
              <span class="ref-label">{{ r.label }}</span>
              @if (r.gone) {
                <span class="ref-gone"><span class="visually-hidden">, </span>{{ goneWords }}</span>
              }
            </li>
          }
        </ul>
      }
      @if (long()) {
        <button
          type="button"
          class="ghost"
          [attr.aria-expanded]="expanded()"
          (click)="expanded.set(!expanded())"
        >
          {{ expanded() ? ('Show less' | t) : ('Show more' | t) }}
        </button>
      }
      @for (a of unseen(); track a.id) {
        <p class="unseen">
          <span class="unseen-name" dir="auto">{{ a.name || ('Attachment' | t) }}</span>
          <span>{{ unseenWords }}</span>
          <button type="button" class="ghost" (click)="includeAgain.emit([a])">
            {{ includeWords }}
          </button>
        </p>
      }
      @if (line(); as l) {
        <p class="local-line" [class.bad]="m.local === 'failed'">
          {{ l }}
          @if (m.local === 'failed') {
            <button type="button" class="ghost" (click)="retrySend.emit()">
              {{ 'Retry' | t }}
            </button>
            <button type="button" class="ghost" (click)="editFailed.emit()">
              {{ 'Edit' | t }}
            </button>
          } @else {
            <button type="button" class="ghost" (click)="cancelHeld.emit()">
              {{ 'Cancel' | t }}
            </button>
          }
        </p>
      }
      <div class="meta">
        @if (versions(); as v) {
          <app-version-nav
            [info]="v"
            [disabled]="running()"
            (switchTo)="switchVersion.emit($event)"
            (blocked)="blocked.set(true)"
          />
        }
        @if (m.id !== null) {
          <button
            type="button"
            class="ghost"
            data-action="edit"
            [attr.aria-label]="'Edit message' | t"
            [attr.aria-disabled]="running() || offline() ? 'true' : null"
            (click)="onEdit()"
          >
            {{ 'Edit' | t }}
          </button>
        }
        <button
          type="button"
          class="ghost more"
          [attr.aria-label]="'More actions for your message' | t"
          [attr.aria-expanded]="more()"
          (click)="more() ? closeSheet() : openSheet(false)"
        >
          {{ 'More' | t }}
        </button>
        @if (link(); as href) {
          <!-- A link that opens the chat at this message (CHAT-MSG-15). -->
          <button type="button" class="ghost" data-action="link" (click)="copyLink(href)">
            {{ 'Copy link' | t }}
          </button>
        }
        <app-message-time [at]="m.createdAt" [timeZone]="timeZone()" />
      </div>
      @if (more()) {
        <div
          class="menu sheet"
          role="group"
          [attr.aria-label]="'More actions' | t"
          (keydown.escape)="closeSheet(); $event.stopPropagation()"
        >
          <button type="button" class="ghost row" (click)="copy()">
            {{ copied() ? ('Copied' | t) : ('Copy' | t) }}
          </button>
          @if (m.id !== null) {
            <button
              type="button"
              class="ghost row"
              [attr.aria-disabled]="running() ? 'true' : null"
              (click)="more.set(false); onEdit()"
            >
              {{ 'Edit' | t }}
            </button>
          }
        </div>
      }
      @if (blocked() && (running() || offline())) {
        <p class="blocked" role="status">{{ offline() ? offWords : waitWords }}</p>
      }
    }
  `,
  styles: `
    :host {
      display: flex;
      flex-direction: column;
      align-items: flex-end;
      margin: var(--space-6) 0 var(--space-3);
    }
    .bubble {
      max-width: min(85%, 40rem);
      padding: var(--space-2) var(--space-4);
      border-radius: var(--r-sheet);
      background: var(--sunk);
      color: var(--ink);
      line-height: 1.55;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      cursor: text;
    }
    .bubble.clamped {
      display: -webkit-box;
      -webkit-line-clamp: 12;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }
    .bubble.local {
      opacity: 0.75;
    }
    .bubble.failed {
      opacity: 1;
      border: 1px solid color-mix(in srgb, var(--down) 45%, transparent);
    }
    .att {
      display: block;
      margin-top: var(--space-1);
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .refs {
      display: flex;
      flex-wrap: wrap;
      justify-content: flex-end;
      gap: var(--space-1);
      max-width: min(85%, 40rem);
      margin: var(--space-1) 0 0;
      padding: 0;
      list-style: none;
    }
    .ref {
      display: inline-flex;
      align-items: baseline;
      gap: var(--space-1);
      padding: 2px var(--space-2);
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      color: var(--ink-2);
      font-size: var(--text-xs);
      overflow-wrap: anywhere;
    }
    .ref.gone .ref-label {
      color: var(--muted);
      text-decoration: line-through;
    }
    .ref-gone {
      color: var(--ink-2);
    }
    .unseen {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: flex-end;
      gap: var(--space-1) var(--space-2);
      max-width: min(85%, 40rem);
      margin: var(--space-1) 0 0;
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .unseen-name {
      overflow-wrap: anywhere;
      color: var(--ink);
    }
    .local-line {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: flex-end;
      gap: var(--space-1) var(--space-2);
      margin: var(--space-1) 0 0;
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .local-line.bad {
      color: var(--down);
    }
    .meta {
      display: flex;
      flex-wrap: wrap;
      justify-content: flex-end;
      align-items: center;
      gap: var(--space-1);
      min-height: 28px;
    }
    .blocked {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .ghost[aria-disabled='true'] {
      color: var(--muted);
      cursor: default;
    }
    .ghost {
      min-height: 28px;
      padding: 0 var(--space-2);
      border: 0;
      border-radius: var(--r-ctl);
      background: transparent;
      color: var(--muted);
      font: inherit;
      font-size: var(--text-xs);
      cursor: pointer;
    }
    .ghost:hover {
      background: var(--hover);
      color: var(--ink);
    }
    .ghost:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .ghost {
        min-height: var(--touch-min);
        min-width: var(--touch-min);
      }
    }
    .menu {
      display: flex;
      flex-wrap: wrap;
      justify-content: flex-end;
      gap: var(--space-1);
      margin-top: var(--space-1);
    }
    /* On a touch screen the sheet is one column of full rows (CHAT-PHONE-8). */
    @media (pointer: coarse) {
      .menu.sheet {
        flex-direction: column;
        width: min(100%, 22rem);
        gap: 0;
        padding: var(--space-1) 0;
        border: 1px solid var(--rule);
        border-radius: var(--r-sheet);
        background: var(--raise);
      }
      .menu.sheet .ghost.row {
        width: 100%;
        padding: 0 var(--space-4);
        border-radius: 0;
        color: var(--ink);
        font-size: var(--text-sm);
        text-align: start;
      }
    }
  `,
})
export class UserMessage {
  readonly message = input.required<ChatMessage>();
  readonly versions = input<VersionInfo | null>(null);
  readonly editing = input(false);
  readonly running = input(false);
  readonly busy = input(false);
  readonly timeZone = input(personZone());
  /** Text to reopen the edit with (an edit that was not sent, CHAT-CONV-19). */
  readonly editText = input<string | null>(null);
  /** A later message exists: this one's images and frames are no longer sent (CHAT-ATT-12). */
  readonly earlier = input(false);
  /** A link that opens the chat at this message (CHAT-MSG-15). */
  readonly link = input<string | null>(null);

  readonly startEdit = output<void>();
  readonly cancelEdit = output<void>();
  readonly submitEdit = output<string>();
  readonly switchVersion = output<number>();
  readonly retrySend = output<void>();
  readonly editFailed = output<void>();
  readonly cancelHeld = output<void>();
  /** Include again: hand an image or video back to the composer (CHAT-ATT-12). */
  readonly includeAgain = output<readonly AttachmentRef[]>();

  /** Over 12 lines collapses with Show more (CHAT-MSG-8). */
  protected readonly long = computed(() => isLong(this.message().text));
  protected readonly expanded = signal(false);
  /** Edit was tried while a turn runs: the reason shows until it ends (CHAT-QUEUE-15). */
  protected readonly blocked = signal(false);
  protected readonly waitWords = COPY['C-EDIT-3'];
  /** A chip whose thing was deleted or archived since (CHAT-LIST-11). */
  protected readonly goneWords = COPY['C-TOOL-14'];
  /** Offline the chat is read-only: Edit waits for the connection (CHAT-PHONE-17). */
  private readonly net = inject(ConnectivityService, { optional: true });
  protected readonly offline = computed(() => !(this.net?.online() ?? true));
  protected readonly offWords = COPY['C-OFF-READ'];

  constructor() {
    effect(() => {
      if (!this.running() && !this.offline()) untracked(() => this.blocked.set(false));
    });
  }
  protected readonly line = computed(() => localLine(this.message()));
  protected readonly unseenWords = SHELL_COPY['C-ATT-12'];
  protected readonly includeWords = SHELL_COPY['C-ATT-12-BUTTON'];
  /**
   * Images and video frames reach the model only in the turn they were
   * attached (the server sends them with the current message only); text
   * files go with every turn, so only images and videos get the note.
   */
  protected readonly unseen = computed(() =>
    this.earlier() ? this.message().attachmentRefs.filter((a) => a.kind !== 'text') : [],
  );
  protected readonly when = computed(() => shortTime(this.message().createdAt, this.timeZone()));
  protected readonly attachments = computed(() => {
    const n = this.message().attachmentIds.length;
    return n === 1 ? t('1 attachment') : t('{n} attachments', { n });
  });

  /**
   * A click edits with a mouse, unless the reader is selecting text. On a
   * touch screen a stray tap while reading must not open the keyboard: the
   * Edit button does it there, as in the Claude phone app.
   */
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  private readonly announcer = inject(ANNOUNCER, { optional: true });
  /** The Copy and Edit sheet is open (CHAT-PHONE-8, CHAT-PHONE-13). */
  readonly more = signal(false);
  protected readonly copied = signal(false);

  openSheet(focusFirst: boolean): void {
    this.more.set(true);
    if (!focusFirst) return;
    afterNextRender(
      () => this.host.nativeElement.querySelector<HTMLButtonElement>('.menu button')?.focus(),
      { injector: this.injector },
    );
  }

  protected closeSheet(): void {
    this.more.set(false);
    this.host.nativeElement.querySelector<HTMLButtonElement>('button.more')?.focus();
  }

  protected async copy(): Promise<void> {
    this.more.set(false);
    const ok = await copyText(this.message().text);
    if (!ok) {
      this.announcer?.announce(t('Cannot copy. Select the text instead.'));
      return;
    }
    this.copied.set(true);
    this.announcer?.announce(COPY['C-A11Y-19']);
    setTimeout(() => this.copied.set(false), 2000);
  }

  protected onBubbleClick(): void {
    const sel = typeof window !== 'undefined' ? window.getSelection() : null;
    if (sel && sel.toString().length > 0) return;
    if (this.message().id === null) return;
    if (typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches) return;
    this.onEdit();
  }

  protected async copyLink(href: string): Promise<void> {
    const ok = await copyText(href);
    this.announcer?.announce(ok ? t('Link copied') : t('Cannot copy. Select the text instead.'));
  }

  protected onEdit(): void {
    if (this.running() || this.offline()) {
      this.blocked.set(true);
      return;
    }
    this.blocked.set(false);
    this.startEdit.emit();
  }
}
