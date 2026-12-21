import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';

import { plainText } from '../../../shared/markdown/marked-renderer';
import { copyText } from '../../../shared/ui/copy-button';
import { ConnectivityService } from '../../../core/pwa/connectivity.service';
import { ANNOUNCER } from '../contracts';
import { COPY } from './copy';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';

export type MessageAction = 'retry' | 'regenerate' | 'branch' | 'edit';

export interface FeedbackChoice {
  rating: 'up' | 'down' | null;
  note?: string;
  share?: boolean;
}

/**
 * Actions under a finished answer (CHAT-MSG-8, CHAT-MSG-9, CHAT-FB-1): Copy,
 * Copy as Markdown, feedback, and More (answer again, copy to a new chat).
 * Always reachable by keyboard; on touch a long press on the answer opens More.
 * Offline the answer is read-only: Copy works, the rest waits for the
 * connection and says so (CHAT-PHONE-17).
 */
@Component({
  imports: [TranslatePipe],
  selector: 'app-message-actions',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="acts" role="group" [attr.aria-label]="'Answer actions' | t">
      <button type="button" class="act" (click)="copy(false)">
        {{ copied() === 'plain' ? ('Copied' | t) : ('Copy' | t) }}
      </button>
      <button type="button" class="act" (click)="copy(true)">
        {{ copied() === 'md' ? ('Copied' | t) : ('Copy as Markdown' | t) }}
      </button>
      <button
        type="button"
        class="act icon"
        [attr.aria-label]="'Good answer' | t"
        [attr.aria-pressed]="rating() === 'up'"
        [disabled]="offline()"
        (click)="rate('up')"
      >
        <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
          <path
            d="M5 7v7H2.5V7zM5 7l3-5c1 0 1.8.8 1.6 1.8L9.2 6H13a1 1 0 0 1 1 1.2l-1.1 5.6a1.5 1.5 0 0 1-1.5 1.2H5"
            fill="none"
            stroke="currentColor"
            stroke-width="1.3"
            stroke-linejoin="round"
          />
        </svg>
      </button>
      <button
        type="button"
        class="act icon"
        [attr.aria-label]="'Bad answer' | t"
        [attr.aria-pressed]="rating() === 'down'"
        [disabled]="offline()"
        (click)="rate('down')"
      >
        <svg
          viewBox="0 0 16 16"
          width="14"
          height="14"
          aria-hidden="true"
          style="transform: rotate(180deg)"
        >
          <path
            d="M5 7v7H2.5V7zM5 7l3-5c1 0 1.8.8 1.6 1.8L9.2 6H13a1 1 0 0 1 1 1.2l-1.1 5.6a1.5 1.5 0 0 1-1.5 1.2H5"
            fill="none"
            stroke="currentColor"
            stroke-width="1.3"
            stroke-linejoin="round"
          />
        </svg>
      </button>
      <button type="button" class="act" [attr.aria-expanded]="more()" (click)="more.set(!more())">
        {{ 'More' | t }}
      </button>
    </div>
    @if (more()) {
      <div class="menu" role="group" [attr.aria-label]="'More actions' | t">
        @if (canRegenerate()) {
          <button type="button" class="act" [disabled]="offline()" (click)="pick('regenerate')">
            {{ 'Answer again' | t }}
          </button>
        }
        <button type="button" class="act" [disabled]="offline()" (click)="pick('branch')">
          {{ 'Copy to a new chat' | t }}
        </button>
        @if (offline()) {
          <p class="off">{{ offlineText }}</p>
        }
      </div>
    }
    @if (asking()) {
      <form class="fb" (submit)="$event.preventDefault(); sendNote()">
        <label [for]="noteId">{{ fbLabel }}</label>
        <textarea
          [id]="noteId"
          rows="2"
          [value]="note()"
          (input)="note.set($any($event.target).value)"
        ></textarea>
        <label class="share"
          ><input
            type="checkbox"
            [checked]="share()"
            (change)="share.set($any($event.target).checked)"
          />
          {{ shareLabel }}</label
        >
        <div class="row">
          <button type="submit" class="act">{{ 'Send' | t }}</button>
          <button type="button" class="act" (click)="asking.set(false)">{{ 'Skip' | t }}</button>
        </div>
      </form>
    }
  `,
  styles: `
    :host {
      display: block;
      margin-top: var(--space-1);
    }
    .acts,
    .menu,
    .row {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1);
    }
    .menu {
      margin-top: var(--space-1);
    }
    .act {
      display: inline-grid;
      place-items: center;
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
    .act.icon {
      width: 28px;
      padding: 0;
    }
    .act:disabled {
      cursor: not-allowed;
      opacity: 0.5;
    }
    .off {
      flex-basis: 100%;
      margin: 0;
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .act:hover:not(:disabled),
    .act[aria-pressed='true'] {
      background: var(--hover);
      color: var(--ink);
    }
    .act:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .act,
      .act.icon {
        min-width: var(--touch-min);
        min-height: var(--touch-min);
      }
    }
    .fb {
      display: grid;
      gap: var(--space-2);
      max-width: 32rem;
      margin-top: var(--space-2);
      font-size: var(--text-sm);
    }
    textarea {
      padding: var(--space-2);
      border: 1px solid var(--rule-control);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
    }
    .share {
      display: flex;
      gap: var(--space-2);
      align-items: center;
      color: var(--ink-2);
    }
  `,
})
export class MessageActions {
  readonly markdown = input.required<string>();
  readonly rating = input<'up' | 'down' | null>(null);
  readonly canRegenerate = input(true);
  readonly act = output<MessageAction>();
  readonly feedback = output<FeedbackChoice>();

  private readonly announcer = inject(ANNOUNCER);
  private readonly net = inject(ConnectivityService, { optional: true });
  protected readonly offline = computed(() => !(this.net?.online() ?? true));
  protected readonly offlineText = COPY['C-OFF-READ'];
  protected readonly fbLabel = COPY['C-FB-1'];
  protected readonly shareLabel = COPY['C-FB-1-share'];
  protected readonly noteId = `fb-${Math.random().toString(36).slice(2, 8)}`;
  protected readonly copied = signal<'plain' | 'md' | null>(null);
  readonly more = signal(false);
  protected readonly asking = signal(false);
  protected readonly note = signal('');
  protected readonly share = signal(false);

  async copy(asMarkdown: boolean): Promise<void> {
    const text = asMarkdown ? this.markdown() : plainText(this.markdown());
    const ok = await copyText(text);
    if (!ok) {
      this.announcer.announce(t('Cannot copy. Select the text instead.'));
      return;
    }
    this.copied.set(asMarkdown ? 'md' : 'plain');
    this.announcer.announce(COPY['C-A11Y-19']);
    setTimeout(() => this.copied.set(null), 2000);
  }

  rate(r: 'up' | 'down'): void {
    const next = this.rating() === r ? null : r;
    this.feedback.emit({ rating: next });
    this.asking.set(next === 'down');
  }

  protected sendNote(): void {
    this.feedback.emit({
      rating: 'down',
      note: this.note().trim() || undefined,
      share: this.share(),
    });
    this.asking.set(false);
    this.note.set('');
  }

  protected pick(a: MessageAction): void {
    this.more.set(false);
    this.act.emit(a);
  }
}
