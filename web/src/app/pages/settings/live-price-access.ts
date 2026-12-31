import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import { LivePricesApi } from '../../api/live-prices.service';
import type { LivePriceAnswerRequest } from '../../api/models';
import { formatDate, isoDay } from '../../core/format/format';
import { FormFocusService } from '../../core/forms/form-focus.service';
import { ApiError } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { type SegmentOption, Segmented } from '../../shared/ui/segmented';
import { ErrorState, LoadingState } from '../../shared/ui/states';

type Answer = LivePriceAnswerRequest['answer'];

const VENDOR_NAMES: Readonly<Record<string, string>> = { eodhd: 'EODHD' };

/**
 * Who sees the install's live prices, and where an admin writes down what
 * the data vendor answered (REQ-LEAD-LIVE-9). Only a written agreement opens
 * them to others. Every answer stays on record.
 */
@Component({
  selector: 'app-live-price-access',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ErrorState, LoadingState, Segmented, TranslatePipe],
  template: `
    <h4 id="live-access-title">{{ 'Who sees real-time prices' | t }}</h4>
    @if (access.error(); as err) {
      <app-error-state
        item
        [title]="'Could not load who sees real-time prices' | t"
        [error]="err"
        (retry)="access.reload()"
      />
    } @else if (!access.hasValue()) {
      <app-loading-state [label]="'Loading who sees real-time prices' | t" [rows]="2" />
    } @else {
      <p class="who">{{ who() }}</p>
      <p class="muted">{{ why() }}</p>
      @if (access.value().can_be_shared) {
        @if (!open()) {
          <button type="button" class="btn" (click)="start()">
            {{ 'Record the answer from {vendor}' | t: { vendor: vendor() } }}
          </button>
        } @else {
          <form
            class="form-grid"
            novalidate
            aria-labelledby="live-access-title"
            (submit)="$event.preventDefault(); save()"
          >
            <div class="field">
              <span class="label">{{ 'Their answer' | t }}</span>
              <app-segmented
                [label]="'Their answer' | t"
                [options]="answers"
                [value]="answer()"
                (valueChange)="answer.set($event)"
              />
            </div>
            <div class="field">
              <label for="lpa-day">{{ 'Date on the answer' | t }}</label>
              <input
                id="lpa-day"
                class="input num"
                type="date"
                required
                [max]="today"
                [value]="day()"
                (input)="day.set($any($event.target).value)"
              />
            </div>
            <div class="field">
              <label for="lpa-note">{{ 'Where you keep it' | t }}</label>
              <input
                id="lpa-note"
                class="input"
                required
                maxlength="500"
                [placeholder]="'e.g. Email of 3 March, in the contracts folder' | t"
                [value]="note()"
                (input)="note.set($any($event.target).value)"
              />
            </div>
            @if (problem(); as p) {
              <p class="form-error" role="alert">{{ p }}</p>
            }
            <div class="actions">
              <button type="submit" class="btn btn-primary" [disabled]="busy()">
                {{ 'Save the answer' | t }}
              </button>
              <button type="button" class="btn btn-ghost" (click)="open.set(false)">
                {{ 'Cancel' | t }}
              </button>
            </div>
          </form>
        }
      }
    }
  `,
  styles: `
    :host {
      display: grid;
      justify-items: start;
      gap: var(--space-3);
      min-width: 0;
      margin-top: var(--space-6);
    }
    h4 {
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
    }
    .who {
      margin: 0;
      font-size: var(--text-md);
    }
    .muted {
      max-width: 65ch;
      margin: 0;
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    form {
      width: 100%;
      max-width: 28rem;
    }
    .label {
      color: var(--ink-2);
      font-size: var(--text-compact);
      font-weight: var(--weight-label);
    }
  `,
})
export class LivePriceAccess {
  private readonly api = inject(LivePricesApi);
  private readonly toasts = inject(ToastService);
  private readonly formFocus = inject(FormFocusService);

  protected readonly access = resource({ loader: () => this.api.access() });
  protected readonly answers: readonly SegmentOption<Answer>[] = [
    { value: 'agreed', label: msg('They agreed') },
    { value: 'refused', label: msg('They refused') },
  ];
  protected readonly today = isoDay();

  protected readonly open = signal(false);
  protected readonly answer = signal<Answer>('agreed');
  protected readonly day = signal('');
  protected readonly note = signal('');
  protected readonly problem = signal<string | null>(null);
  protected readonly busy = signal(false);

  protected readonly vendor = computed(() => {
    const id = this.access.hasValue() ? this.access.value().source : '';
    return VENDOR_NAMES[id] ?? id.toUpperCase();
  });
  protected readonly who = computed(() => {
    if (!this.access.hasValue()) return '';
    const a = this.access.value();
    if (a.everyone) return t('Everyone who signs in.');
    return a.key_holder
      ? t('Only {name}, who holds the data key.', { name: a.key_holder })
      : t('Only the person who holds the data key.');
  });
  protected readonly why = computed(() => {
    if (!this.access.hasValue()) return '';
    const a = this.access.value();
    const others = t('Everyone else sees the last close, or the prices of their own broker login.');
    if (!a.can_be_shared) {
      return `${t('These prices come from a broker login, so they are never shared.')} ${others}`;
    }
    const said = a.answer;
    if (!said) {
      return `${t('{vendor} has not agreed in writing that others may see them.', { vendor: this.vendor() })} ${others}`;
    }
    const facts = {
      vendor: this.vendor(),
      date: formatDate(said.answered_on),
      note: said.note,
    };
    return said.answer === 'agreed'
      ? t('{vendor} agreed on {date}. Kept here: {note}', facts)
      : `${t('{vendor} refused on {date}. Kept here: {note}', facts)} ${others}`;
  });

  protected start(): void {
    this.answer.set('agreed');
    this.day.set('');
    this.note.set('');
    this.problem.set(null);
    this.open.set(true);
  }

  protected async save(): Promise<void> {
    const day = this.day();
    const note = this.note().trim();
    if (!day || day > this.today) {
      this.formFocus.fail('lpa-day');
      return this.problem.set(t('Enter the date on the answer, today or earlier.'));
    }
    if (!note) {
      this.formFocus.fail('lpa-note');
      return this.problem.set(t('Say where you keep the written answer.'));
    }
    this.busy.set(true);
    this.problem.set(null);
    try {
      this.access.set(await this.api.record({ answer: this.answer(), answered_on: day, note }));
      this.open.set(false);
      this.toasts.success(
        this.answer() === 'agreed'
          ? t('Saved. Everyone who signs in sees real-time prices now.')
          : t('Saved. Only the holder of the data key sees real-time prices.'),
      );
    } catch (err) {
      if (err instanceof ApiError) this.problem.set(err.message);
    } finally {
      this.busy.set(false);
    }
  }
}
