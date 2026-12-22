import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  DestroyRef,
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
import { ReadAloud } from './read-aloud';
import { SaveToJournal } from './save-to-journal';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';

export type MessageAction = 'retry' | 'regenerate' | 'branch' | 'edit';

/** An installed model other than the chat's own, for Answer again with (CHAT-MSG-9). */
export interface OtherModel {
  id: string;
  label: string;
}

export interface FeedbackChoice {
  rating: 'up' | 'down' | null;
  note?: string;
  share?: boolean;
}

/**
 * Actions under a finished answer (CHAT-MSG-2, CHAT-MSG-3, CHAT-FB-1): Copy,
 * Copy as Markdown, feedback, and More. More opens a sheet with every action
 * in one column (copy, answer again, answer again with another model
 * CHAT-MSG-9, read aloud CHAT-MSG-11, copy link CHAT-MSG-15, save to journal
 * CHAT-MSG-10, copy to a new chat, feedback), 44 px rows on a touch screen
 * (CHAT-PHONE-8). While the answer is read aloud a Stop reading button sits
 * in the row. A long press on the answer opens the same sheet, and More is
 * its visible button (CHAT-PHONE-13). Always reachable by keyboard; Escape
 * closes the sheet and returns to More.
 * Offline the answer is read-only: Copy works, the rest waits for the
 * connection and says so (CHAT-PHONE-17).
 */
@Component({
  imports: [TranslatePipe, SaveToJournal],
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
      @if (reading()) {
        <button type="button" class="act" (click)="stopReading()">
          {{ 'Stop reading' | t }}
        </button>
      }
      <button
        type="button"
        class="act more"
        [attr.aria-expanded]="more()"
        (click)="more() ? close() : open(false)"
      >
        {{ 'More' | t }}
      </button>
    </div>
    @if (more()) {
      <div
        class="menu sheet"
        role="group"
        [attr.aria-label]="'More actions' | t"
        (keydown.escape)="close(); $event.stopPropagation()"
      >
        <button type="button" class="act row" (click)="copyAndClose()">{{ 'Copy' | t }}</button>
        @if (canRegenerate()) {
          <button type="button" class="act row" [disabled]="offline()" (click)="pick('regenerate')">
            {{ 'Answer again' | t }}
          </button>
          @for (m of otherModels(); track m.id) {
            <button type="button" class="act row" [disabled]="offline()" (click)="again(m.id)">
              {{ 'Answer again with {model}' | t: { model: m.label } }}
            </button>
          }
        }
        @if (canRead() && !reading()) {
          <button type="button" class="act row" (click)="readAloud()">
            {{ 'Read aloud' | t }}
          </button>
        }
        @if (link(); as href) {
          <button type="button" class="act row" (click)="copyLink(href)">
            {{ 'Copy link' | t }}
          </button>
        }
        @if (journalId() !== null) {
          <button type="button" class="act row" [disabled]="offline()" (click)="openJournal()">
            {{ 'Save to journal' | t }}
          </button>
        }
        <button type="button" class="act row" [disabled]="offline()" (click)="pick('branch')">
          {{ 'Copy to a new chat' | t }}
        </button>
        <button
          type="button"
          class="act row"
          [attr.aria-pressed]="rating() === 'up'"
          [disabled]="offline()"
          (click)="rateAndClose('up')"
        >
          {{ 'Good answer' | t }}
        </button>
        <button
          type="button"
          class="act row"
          [attr.aria-pressed]="rating() === 'down'"
          [disabled]="offline()"
          (click)="rateAndClose('down')"
        >
          {{ 'Bad answer' | t }}
        </button>
        @if (offline()) {
          <p class="off">{{ offlineText }}</p>
        }
      </div>
    }
    @if (journaling(); as id) {
      <app-save-to-journal
        [messageId]="id"
        [markdown]="markdown()"
        (closed)="journaling.set(null)"
      />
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
    /* On a touch screen the sheet is one column of full rows (CHAT-PHONE-8). */
    @media (pointer: coarse) {
      .menu.sheet {
        flex-direction: column;
        flex-wrap: nowrap;
        gap: 0;
        max-width: 22rem;
        padding: var(--space-1) 0;
        border: 1px solid var(--rule);
        border-radius: var(--r-sheet);
        background: var(--raise);
      }
      .menu.sheet .act.row {
        place-items: center start;
        width: 100%;
        min-height: var(--touch-min);
        padding: 0 var(--space-4);
        border-radius: 0;
        color: var(--ink);
        font-size: var(--text-sm);
      }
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
  /** Installed models other than the chat's own (CHAT-MSG-9). */
  readonly otherModels = input<readonly OtherModel[]>([]);
  /** Names this answer for Read aloud (CHAT-MSG-11); null: no Read aloud. */
  readonly readKey = input<string | null>(null);
  /** The answer's language when it differs from the console's, for the voice. */
  readonly lang = input<string | null>(null);
  /** A link that opens the chat at this answer (CHAT-MSG-15). */
  readonly link = input<string | null>(null);
  /** The answer's stored id when you may save it to the journal (CHAT-MSG-10); null: no Save. */
  readonly journalId = input<number | null>(null);
  readonly act = output<MessageAction>();
  /** Answer again with this model id, for this one version (CHAT-MSG-9). */
  readonly regenerateWith = output<string>();
  readonly feedback = output<FeedbackChoice>();

  private readonly announcer = inject(ANNOUNCER);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  private readonly reader = inject(ReadAloud);
  protected readonly canRead = computed(() => this.readKey() !== null && this.reader.available);
  protected readonly reading = computed(
    () => this.readKey() !== null && this.reader.speaking() === this.readKey(),
  );

  private readonly net = inject(ConnectivityService, { optional: true });
  protected readonly offline = computed(() => !(this.net?.online() ?? true));
  protected readonly offlineText = COPY['C-OFF-READ'];
  protected readonly fbLabel = COPY['C-FB-1'];
  protected readonly shareLabel = COPY['C-FB-1-share'];
  protected readonly noteId = `fb-${Math.random().toString(36).slice(2, 8)}`;
  protected readonly copied = signal<'plain' | 'md' | null>(null);
  readonly more = signal(false);
  protected readonly asking = signal(false);
  /** The answer being saved to the journal, while its form is open. */
  protected readonly journaling = signal<number | null>(null);
  protected readonly note = signal('');
  protected readonly share = signal(false);

  constructor() {
    // Leaving the chat stops its voice: an answer you no longer see never talks on.
    inject(DestroyRef).onDestroy(() => {
      if (this.reading()) this.reader.stop();
    });
  }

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

  /** A long press on the answer opens the sheet with focus on its first row (CHAT-PHONE-8). */
  openSheet(): void {
    this.open(true);
  }

  protected open(focusFirst: boolean): void {
    this.more.set(true);
    if (!focusFirst) return;
    afterNextRender(
      () => this.host.nativeElement.querySelector<HTMLButtonElement>('.menu button')?.focus(),
      { injector: this.injector },
    );
  }

  protected close(): void {
    this.more.set(false);
    this.host.nativeElement.querySelector<HTMLButtonElement>('button.more')?.focus();
  }

  protected copyAndClose(): void {
    this.more.set(false);
    void this.copy(false);
  }

  protected rateAndClose(r: 'up' | 'down'): void {
    this.more.set(false);
    this.rate(r);
  }

  protected pick(a: MessageAction): void {
    this.more.set(false);
    this.act.emit(a);
  }

  protected again(modelId: string): void {
    this.more.set(false);
    this.regenerateWith.emit(modelId);
  }

  protected readAloud(): void {
    const key = this.readKey();
    this.more.set(false);
    if (key === null) return;
    if (!this.reader.speak(key, this.markdown(), this.lang())) {
      this.announcer.announce(t('Nothing to read aloud in this answer.'));
    }
  }

  protected stopReading(): void {
    this.reader.stop();
  }

  protected openJournal(): void {
    this.more.set(false);
    this.journaling.set(this.journalId());
  }

  protected async copyLink(href: string): Promise<void> {
    this.more.set(false);
    const ok = await copyText(href);
    this.announcer.announce(ok ? t('Link copied') : t('Cannot copy. Select the text instead.'));
  }
}
