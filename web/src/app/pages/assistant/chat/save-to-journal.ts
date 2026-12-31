import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { AssistantChatService } from '../../../api/assistant-chat.service';
import { JournalService } from '../../../api/journal.service';
import { errorMessage } from '../../../core/http/api-error';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { BusyButton } from '../../../shared/ui/busy-button';
import { WriteError } from '../../../shared/ui/figure-notes';
import { ANNOUNCER } from '../contracts';

type Subject = 'ticker' | 'playbook';

/** A ticker such as AAPL.US: letters and digits, a dot, the market. */
const TICKER = /\b([A-Z][A-Z0-9]{0,9}\.[A-Z]{2,5})\b/;

/** The first ticker an answer names, to start the form with; empty when none. */
export function suggestTicker(markdown: string): string {
  return TICKER.exec(markdown)?.[1] ?? '';
}

/** Ids for the form's labels: unique on the page, nothing secret. */
let nextUid = 0;

/**
 * Save to journal (CHAT-MSG-10): the whole answer becomes a note on a
 * ticker or one of your playbooks. The server keeps the answer's sources
 * and the as-of time of its data; the form only picks where it goes.
 * Inline under the answer, never a modal.
 */
@Component({
  selector: 'app-save-to-journal',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, RouterLink, TranslatePipe, WriteError],
  template: `
    @if (saved(); as s) {
      <p class="done" role="status">
        {{ 'Saved to your journal under {name}.' | t: { name: s } }}
        <a routerLink="/journal" [queryParams]="{ tab: 'notes' }">{{ 'Open notes' | t }}</a>
        <button type="button" class="act" (click)="closed.emit()">{{ 'Close' | t }}</button>
      </p>
    } @else {
      <form class="jn" (submit)="$event.preventDefault(); save()">
        <fieldset>
          <legend>{{ 'Save this answer to your journal' | t }}</legend>
          <div class="kinds" role="radiogroup" [attr.aria-label]="'Save it on' | t">
            <label
              ><input
                type="radio"
                [name]="uid + '-kind'"
                value="ticker"
                [checked]="kind() === 'ticker'"
                (change)="kind.set('ticker')"
              />
              {{ 'A ticker' | t }}</label
            >
            <label
              ><input
                type="radio"
                [name]="uid + '-kind'"
                value="playbook"
                [checked]="kind() === 'playbook'"
                (change)="kind.set('playbook')"
              />
              {{ 'A playbook' | t }}</label
            >
          </div>
          @if (kind() === 'ticker') {
            <label class="field" [for]="uid + '-ticker'">{{ 'Ticker' | t }}</label>
            <input
              [id]="uid + '-ticker'"
              class="input"
              autocomplete="off"
              spellcheck="false"
              maxlength="32"
              placeholder="AAPL.US"
              [value]="ticker()"
              (input)="ticker.set($any($event.target).value)"
            />
          } @else if (playbooks.error()) {
            <app-write-error [message]="'Could not load your playbooks.' | t" />
            <button type="button" class="act" (click)="playbooks.reload()">
              {{ 'Try again' | t }}
            </button>
          } @else if (!playbooks.hasValue()) {
            <p class="muted">{{ 'Loading your playbooks' | t }}</p>
          } @else if (playbooks.value().length === 0) {
            <p class="muted">
              {{ 'You have no playbooks yet.' | t }}
              <a routerLink="/journal" [queryParams]="{ tab: 'playbooks' }">{{
                'Add one in the journal' | t
              }}</a>
            </p>
          } @else {
            <label class="field" [for]="uid + '-pb'">{{ 'Playbook' | t }}</label>
            <select
              [id]="uid + '-pb'"
              class="input"
              [value]="playbookId()"
              (change)="playbookId.set($any($event.target).value)"
            >
              @for (p of playbooks.value(); track p.id) {
                <option [value]="p.id" [selected]="p.id === playbookId()">{{ p.name }}</option>
              }
            </select>
          }
          <p class="muted hint">
            {{ 'The note keeps the answer, its sources and the time of its data.' | t }}
          </p>
        </fieldset>
        <app-write-error [message]="error()" />
        <div class="row">
          <button type="submit" class="act strong" [disabled]="!ready()" [appBusy]="busy()">
            {{ busy() ? ('Saving' | t) : ('Save' | t) }}
          </button>
          <button type="button" class="act" (click)="closed.emit()">{{ 'Cancel' | t }}</button>
        </div>
      </form>
    }
  `,
  styles: `
    :host {
      display: block;
      margin-top: var(--space-2);
      font-size: var(--text-sm);
    }
    .jn {
      display: grid;
      gap: var(--space-2);
      max-width: 32rem;
    }
    fieldset {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      border: 0;
      min-width: 0;
    }
    legend {
      margin-bottom: var(--space-1);
      padding: 0;
      color: var(--ink);
      font-weight: var(--weight-semibold);
    }
    .kinds {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-4);
    }
    .kinds input {
      accent-color: var(--accent);
    }
    .kinds label {
      display: inline-flex;
      gap: var(--space-2);
      align-items: center;
      min-height: 28px;
      color: var(--ink-2);
      cursor: pointer;
    }
    .field {
      color: var(--ink-2);
    }
    .input {
      min-height: 32px;
      padding: 0 var(--space-2);
      border: 1px solid var(--rule-control);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
    }
    input.input {
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
    }
    .input:focus-visible,
    .act:focus-visible,
    .kinds input:focus-visible,
    a:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .hint,
    .muted {
      margin: 0;
      color: var(--muted);
    }
    .row {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1);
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
    .act:hover {
      background: var(--hover);
      color: var(--ink);
    }
    .act.strong {
      color: var(--accent);
      font-weight: var(--weight-semibold);
    }
    .act:disabled,
    .act[aria-disabled='true'] {
      cursor: default;
      opacity: 0.6;
    }
    .done {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      align-items: center;
      margin: 0;
      color: var(--ink-2);
    }
    a {
      color: var(--accent);
      text-underline-offset: 3px;
    }
    @media (pointer: coarse) {
      .act,
      .input,
      .kinds label {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class SaveToJournal {
  /** The stored id of the answer (any of its rows: the server takes the whole answer). */
  readonly messageId = input.required<number>();
  readonly markdown = input.required<string>();
  readonly closed = output<void>();

  private readonly chat = inject(AssistantChatService);
  private readonly journal = inject(JournalService);
  private readonly announcer = inject(ANNOUNCER);

  protected readonly uid = `jn-${++nextUid}`;
  protected readonly kind = signal<Subject>('ticker');
  protected readonly ticker = linkedSignal(() => suggestTicker(this.markdown()));
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  /** The ticker or playbook name the note went under, once saved. */
  protected readonly saved = signal<string | null>(null);

  protected readonly playbooks = resource({
    params: () => (this.kind() === 'playbook' ? true : undefined),
    loader: () => this.journal.playbooks(),
  });
  protected readonly playbookId = linkedSignal(() =>
    this.playbooks.hasValue() ? (this.playbooks.value()[0]?.id ?? '') : '',
  );

  protected readonly ready = computed(() =>
    this.kind() === 'ticker' ? this.ticker().trim() !== '' : this.playbookId() !== '',
  );

  async save(): Promise<void> {
    if (!this.ready() || this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    try {
      const body =
        this.kind() === 'ticker'
          ? { ticker: this.ticker().trim() }
          : { playbookId: this.playbookId() };
      const done = await this.chat.saveToJournal(this.messageId(), body);
      this.saved.set(done.subjectName);
      this.announcer.announce(t('Saved to your journal under {name}.', { name: done.subjectName }));
    } catch (err) {
      this.error.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }
}
