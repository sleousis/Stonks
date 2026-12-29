import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  resource,
  signal,
  untracked,
} from '@angular/core';

import { IngestService } from '../../api/ingest.service';
import type { FilingReviewView, ReviewFigure } from '../../api/models';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate, formatNumber, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { DataTabs } from './data-tabs';
import { SCALES, type Scale, fullAmount, perShare, readAmount } from './filing-amount';

const SCALE_WORDS: Readonly<Record<Scale, string>> = {
  1: msg('Full amounts'),
  1_000: msg('Thousands'),
  1_000_000: msg('Millions'),
};

/**
 * System > Data > Filing review (REQ-LEAD-HIST-16): a person opens each of 30
 * filings and types five figures as the filing prints them. The stored
 * figure stays hidden until then, so the reading is the person's own. One
 * filing at a time, because one document is open at a time.
 */
@Component({
  selector: 'app-filing-review-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    DataTabs,
    EmptyState,
    ErrorState,
    GuardedSection,
    LoadingState,
    PageHeader,
    TranslatePipe,
  ],
  template: `
    <app-page-header
      [title]="'Filing review' | t"
      [description]="
        'Check figures Stonks stored against the filings the companies made. Nobody but you can do this part.'
          | t
      "
    />
    <app-data-tabs />

    @if (shown(); as v) {
      <section *appSection class="score" aria-labelledby="score-title">
        <h2 id="score-title" class="visually-hidden">{{ 'Score' | t }}</h2>
        <p class="score-line">{{ scoreLine(v) }}</p>
        <div
          class="meter"
          role="meter"
          [attr.aria-label]="'Figures read' | t"
          aria-valuemin="0"
          [attr.aria-valuenow]="v.checked"
          [attr.aria-valuemax]="v.required"
          [attr.aria-valuetext]="scoreLine(v)"
        >
          <span class="fill" [style.inline-size.%]="(v.checked / v.required) * 100"></span>
        </div>
        <p class="note" role="status">{{ verdict(v) }}</p>
        @if (v.read_again) {
          <p class="note muted">
            {{
              'Figures you read more than once: {n}. The newest reading counts and the earlier ones are kept.'
                | t: { n: num(v.read_again) }
            }}
          </p>
        }
      </section>

      @if (filing(); as f) {
        <section *appSection class="page-section" aria-labelledby="filing-title">
          <div class="picker">
            <button
              type="button"
              class="btn"
              [disabled]="at() === 0 || busy()"
              (click)="go(at() - 1)"
            >
              {{ 'Previous filing' | t }}
            </button>
            <div class="field">
              <label for="fr-filing">{{ 'Filing' | t }}</label>
              <select
                id="fr-filing"
                class="input"
                [disabled]="busy()"
                (change)="go(+$any($event.target).value)"
              >
                @for (one of v.filings; track one.accession_number; let i = $index) {
                  <option [value]="i" [selected]="i === at()">{{ option(i) }}</option>
                }
              </select>
            </div>
            <button
              type="button"
              class="btn"
              [disabled]="at() === v.filings.length - 1 || busy()"
              (click)="go(at() + 1)"
            >
              {{ 'Next filing' | t }}
            </button>
          </div>

          <div class="filing-head">
            <div>
              <h2 id="filing-title">
                <span class="num-text">{{ f.ticker }}</span> {{ f.form }}
              </h2>
              @if (f.filing_date) {
                <p class="muted filed">{{ 'Filed {date}' | t: { date: day(f.filing_date) } }}</p>
              }
            </div>
            <a class="btn" [href]="f.document_url" target="_blank" rel="noopener noreferrer">
              {{ 'Open the filing' | t }}
              <span class="visually-hidden">{{ '(opens in a new tab)' | t }}</span>
            </a>
          </div>

          <form novalidate (submit)="$event.preventDefault(); save()">
            <div class="field scale">
              <label for="fr-scale">{{ 'The filing prints amounts in' | t }}</label>
              <select
                id="fr-scale"
                class="input"
                aria-describedby="fr-help"
                (change)="scale.set($any(+$any($event.target).value))"
              >
                @for (s of scales; track s) {
                  <option [value]="s" [selected]="s === scale()">{{ scaleWords[s] | t }}</option>
                }
              </select>
            </div>
            <p id="fr-help" class="note muted">
              {{
                'Type each figure as the filing prints it, for example 1,234.5, or (56) for a loss.'
                  | t
              }}
            </p>
            <ul class="figures">
              @for (g of f.figures; track g.id) {
                <li>
                  <div class="what">
                    <label [attr.for]="'fr-' + g.id">{{ name(g) }}</label>
                    <span class="muted period">{{ period(g) }}</span>
                    <span class="muted period">{{ unit(g) }}</span>
                  </div>
                  <div class="entry">
                    <input
                      class="input num"
                      type="text"
                      inputmode="text"
                      autocomplete="off"
                      [id]="'fr-' + g.id"
                      [value]="typed()[g.id] ?? ''"
                      [attr.aria-invalid]="bad().has(g.id) ? 'true' : null"
                      [attr.aria-describedby]="'fr-out-' + g.id"
                      (input)="type(g.id, $any($event.target).value)"
                    />
                    <div class="outcome" [id]="'fr-out-' + g.id">
                      @if (bad().has(g.id)) {
                        <span class="loss">{{ 'Write it like 1,234.5 or (56).' | t }}</span>
                      } @else if (g.matches !== null && g.matches !== undefined) {
                        <span [class.loss]="!g.matches" [class.gain]="g.matches">
                          {{ g.matches ? ('It matches.' | t) : ('It differs.' | t) }}
                        </span>
                        <span>
                          {{ 'You read' | t }}
                          <span class="num-text">{{ amount(g.document_value) }}</span>.
                          {{ 'Stored' | t }}
                          <span class="num-text">{{ amount(g.stored_value) }}</span>.
                        </span>
                        @if (g.later_value !== null && g.later_value !== undefined) {
                          <span class="muted">
                            {{ 'A later filing corrected it to' | t }}
                            <span class="num-text">{{ amount(g.later_value) }}</span>.
                          </span>
                        }
                      }
                    </div>
                  </div>
                </li>
              }
            </ul>
            @if (failed(); as err) {
              <app-error-state
                [title]="'Could not save what you read' | t"
                [error]="err"
                (retry)="save()"
              />
            }
            <div class="actions">
              <button
                type="submit"
                class="btn btn-primary"
                [disabled]="busy() || !entered()"
                [attr.aria-busy]="busy()"
              >
                {{ busy() ? ('Saving…' | t) : ('Save and compare' | t) }}
              </button>
              @if (nextOpen() !== null) {
                <button type="button" class="btn" [disabled]="busy()" (click)="go(nextOpen()!)">
                  {{ 'Next unread filing' | t }}
                </button>
              }
            </div>
          </form>
        </section>
      }

      <section *appSection class="page-section" aria-labelledby="vendor-title">
        <div class="section-head">
          <h2 id="vendor-title">{{ 'What the first filings add' | t }}</h2>
        </div>
        @if (v.vendor.share !== null && v.vendor.share !== undefined) {
          <p class="vendor-line">
            <span class="num-text">{{ pct(v.vendor.share) }}</span>
            {{ 'of the figures as first filed now read differently at the data vendor.' | t }}
          </p>
          <p class="note muted">
            {{
              '{differ} of {compared} figures of {companies} companies.'
                | t
                  : {
                      differ: num(v.vendor.differ),
                      compared: num(v.vendor.compared),
                      companies: num(v.vendor.companies),
                    }
            }}
            @if (v.vendor.small) {
              {{ 'The share is small, so reading the first filings changes little here.' | t }}
            } @else {
              {{ 'A test on the vendor figures alone would have seen later corrections.' | t }}
            }
          </p>
        } @else {
          <p class="note">
            {{ 'No figure is stored from both the filings and the data vendor yet.' | t }}
          </p>
        }
      </section>

      <section *appSection class="page-section" aria-labelledby="again-title">
        <div class="section-head">
          <h2 id="again-title">{{ 'Start again' | t }}</h2>
        </div>
        <p class="note">
          {{
            'These filings were drawn on {date}. A new draw picks others and starts the count at zero.'
              | t: { date: day(v.created_at) }
          }}
        </p>
        <button type="button" class="btn again" [disabled]="busy()" (click)="redraw(v)">
          {{ 'Draw new filings' | t }}
        </button>
      </section>
    } @else if (review.error(); as err) {
      <app-error-state
        [title]="'Could not load the filing review' | t"
        [error]="err"
        (retry)="review.reload()"
      />
    } @else if (review.isLoading()) {
      <app-loading-state [label]="'Loading the filing review' | t" [rows]="5" />
    } @else {
      <app-empty-state
        [title]="'No filings drawn yet' | t"
        [message]="
          'Stonks picks 30 filings at random, 10 of them later corrected. You read five figures in each, about 150 in all, and can stop and come back at any time.'
            | t
        "
      >
        <button
          type="button"
          class="btn btn-primary"
          [disabled]="busy()"
          [attr.aria-busy]="busy()"
          (click)="draw(false)"
        >
          {{ busy() ? ('Drawing…' | t) : ('Draw 30 filings' | t) }}
        </button>
      </app-empty-state>
      @if (failed(); as err) {
        <app-error-state
          [title]="'Could not draw the filings' | t"
          [error]="err"
          (retry)="draw(false)"
        />
      }
    }
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
      min-width: 0;
    }
    .page-section {
      margin-top: var(--section-gap);
    }
    .score {
      padding-bottom: var(--space-4);
      border-bottom: 1px solid var(--rule);
    }
    .score-line,
    .vendor-line {
      margin: 0 0 var(--space-2);
      font-size: var(--text-lead);
      font-weight: var(--weight-semibold);
      max-width: 65ch;
    }
    .vendor-line {
      margin-top: var(--space-3);
    }
    .meter {
      position: relative;
      block-size: 8px;
      max-inline-size: 40rem;
      border-radius: var(--radius-xs);
      background: var(--sunk);
      overflow: hidden;
    }
    .fill {
      position: absolute;
      inset-block: 0;
      inset-inline-start: 0;
      background: var(--ink);
    }
    .note {
      margin: var(--space-3) 0 0;
      font-size: var(--text-sm);
      max-width: 70ch;
    }
    .picker {
      display: flex;
      align-items: end;
      gap: var(--space-3);
    }
    .picker .field {
      flex: 0 1 24rem;
      min-width: 0;
    }
    .picker .input {
      width: 100%;
    }
    .filing-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3) var(--space-5);
      max-width: 52rem;
      margin: var(--space-6) 0 var(--space-4);
    }
    .filing-head h2,
    .filed {
      margin: 0;
    }
    .filed {
      font-size: var(--text-sm);
    }
    .scale {
      max-width: 16rem;
    }
    .figures {
      max-width: 52rem;
      margin: var(--space-4) 0 0;
      padding: 0;
      list-style: none;
      border-top: 1px solid var(--rule);
    }
    .figures li {
      display: grid;
      grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
      gap: var(--space-2) var(--space-5);
      padding: var(--space-4) 0;
      border-bottom: 1px solid var(--rule);
    }
    .what {
      display: grid;
      align-content: start;
      gap: 2px;
    }
    .what label {
      font-weight: var(--weight-semibold);
    }
    .period {
      font-size: var(--text-sm);
    }
    .entry .input {
      width: 100%;
    }
    .outcome {
      display: flex;
      flex-wrap: wrap;
      gap: 2px var(--space-3);
      min-height: 1.5em;
      margin-top: var(--space-2);
      font-size: var(--text-sm);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-3);
      margin-top: var(--space-4);
    }
    .again {
      margin-top: var(--space-3);
    }
    @include bp.phone {
      .picker {
        flex-wrap: wrap;
      }
      .picker .field {
        order: -1;
        flex: 1 1 100%;
      }
      .picker .btn,
      .actions .btn,
      .filing-head .btn,
      .again {
        flex: 1 1 auto;
        min-height: var(--touch-min);
      }
      .actions .btn,
      .filing-head .btn {
        flex-basis: 100%;
      }
      .again {
        width: 100%;
      }
      .figures li {
        grid-template-columns: minmax(0, 1fr);
      }
      .scale {
        max-width: none;
      }
    }
  `,
})
export class FilingReviewPage {
  private readonly api = inject(IngestService);
  private readonly confirm = inject(ConfirmService);

  protected readonly review = resource({ loader: () => this.api.filingReview() });
  /** The newest view: the last read, or what a save answered since. */
  protected readonly shown = linkedSignal<FilingReviewView | null>(() =>
    this.review.hasValue() ? (this.review.value() ?? null) : null,
  );
  /** Changes with a new draw only, so a save never moves the page. */
  private readonly drawId = computed(() => this.shown()?.id);
  /** Opens on the first filing with a figure left to read. */
  protected readonly at = linkedSignal<number | undefined, number>({
    source: this.drawId,
    computation: () => untracked(() => this.firstOpen(-1) ?? 0),
  });
  protected readonly filing = computed(() => this.shown()?.filings[this.at()] ?? null);
  protected readonly nextOpen = computed(() => {
    const next = this.firstOpen(this.at());
    return next === this.at() ? null : next;
  });

  protected readonly scales = SCALES;
  protected readonly scaleWords = SCALE_WORDS;
  protected readonly scale = signal<Scale>(1_000_000);
  protected readonly typed = signal<Readonly<Record<number, string>>>({});
  protected readonly bad = signal<ReadonlySet<number>>(new Set());
  protected readonly busy = signal(false);
  protected readonly failed = signal<unknown>(null);
  protected readonly entered = computed(() =>
    (this.filing()?.figures ?? []).some((g) => this.typed()[g.id]?.trim()),
  );

  /** The first filing after `from`, going round, with a figure left to read. */
  private firstOpen(from: number): number | null {
    const filings = this.shown()?.filings ?? [];
    for (let step = 1; step <= filings.length; step++) {
      const i = (from + step + filings.length) % filings.length;
      if (filings[i].figures.some((g) => !g.readings)) return i;
    }
    return null;
  }

  protected go(i: number): void {
    this.at.set(i);
    this.typed.set({});
    this.bad.set(new Set());
    this.failed.set(null);
  }

  protected type(id: number, text: string): void {
    this.typed.update((all) => ({ ...all, [id]: text }));
    if (this.bad().has(id)) this.bad.update((s) => new Set([...s].filter((x) => x !== id)));
  }

  /** Keep every figure typed. One that cannot be read stops them all. */
  protected async save(): Promise<void> {
    const figures = (this.filing()?.figures ?? []).filter((g) => this.typed()[g.id]?.trim());
    const wrong = figures.filter((g) => readAmount(this.typed()[g.id]) === null);
    this.bad.set(new Set(wrong.map((g) => g.id)));
    if (wrong.length || !figures.length || this.busy()) return;
    this.busy.set(true);
    this.failed.set(null);
    try {
      for (const g of figures) {
        const value = fullAmount(readAmount(this.typed()[g.id])!, g, this.scale());
        this.shown.set(await this.api.readFilingFigure(g.id, value));
        this.typed.update(({ [g.id]: _saved, ...rest }) => rest);
      }
    } catch (err) {
      this.failed.set(err);
    } finally {
      this.busy.set(false);
    }
  }

  protected async redraw(v: FilingReviewView): Promise<void> {
    if (v.checked) {
      const sure = await this.confirm.confirm({
        title: t('Draw new filings?'),
        message: t('Figures you have read: {n}. A new draw starts at zero.', {
          n: this.num(v.checked),
        }),
        confirmLabel: t('Draw new filings'),
      });
      if (!sure) return;
    }
    await this.draw(true);
  }

  protected async draw(replace: boolean): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.failed.set(null);
    try {
      this.shown.set(await this.api.drawFilingReview(replace));
      this.typed.set({});
    } catch (err) {
      this.failed.set(err);
    } finally {
      this.busy.set(false);
    }
  }

  protected scoreLine(v: FilingReviewView): string {
    return t('{checked} of {required} figures read, {matched} match', {
      checked: this.num(v.checked),
      required: this.num(v.required),
      matched: this.num(v.matched),
    });
  }

  protected verdict(v: FilingReviewView): string {
    const need = { need: this.num(v.required - v.allowed_misses), required: this.num(v.required) };
    if (v.passed) return t('The review passes: at least {need} of {required} match.', need);
    if (v.complete || v.checked - v.matched > v.allowed_misses)
      return t('The review does not pass: at least {need} of {required} must match.', need);
    return t('At least {need} of {required} must match.', need);
  }

  protected option(i: number): string {
    const f = this.shown()!.filings[i];
    const read = f.figures.filter((g) => g.readings).length;
    return t('{n}. {ticker} {form}, {read} of {all} read', {
      n: i + 1,
      ticker: f.ticker,
      form: f.form ?? '',
      read,
      all: f.figures.length,
    });
  }

  /** The stored name as people write it: "Net income". The filing is in English too. */
  protected name(g: ReviewFigure): string {
    const words = g.line_item.replace(/_/g, ' ');
    return words.charAt(0).toUpperCase() + words.slice(1);
  }

  protected period(g: ReviewFigure): string {
    return g.period_start
      ? t('{from} to {to}', { from: formatDate(g.period_start), to: formatDate(g.period_end) })
      : t('On {date}', { date: formatDate(g.period_end) });
  }

  protected unit(g: ReviewFigure): string {
    if (perShare(g))
      return t('{currency} per share, as printed', { currency: g.unit.split('/')[0] });
    return g.unit === 'shares' ? t('Number of shares') : g.unit;
  }

  protected amount(value: number | null | undefined): string {
    return formatNumber(value, { digits: value && Math.abs(value) < 1000 ? 2 : 0 });
  }

  protected num(value: number): string {
    return formatNumber(value, { digits: 0 });
  }

  protected pct(value: number): string {
    return formatPercent(value, { digits: 1 });
  }

  protected day(value: string): string {
    return formatDate(value.slice(0, 10));
  }
}
