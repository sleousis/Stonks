import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import { ControlsReviewService } from '../../api/controls-review.service';
import type { ControlsReviewView, LimitLineView, SoakLineView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, formatDateTime } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { FirstView } from '../../shared/first-view';
import { BusyButton } from '../../shared/ui/busy-button';
import { CopyButton } from '../../shared/ui/copy-button';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { HALT_KIND_LABEL } from './halt-labels';

/** The command that runs the kill switch drill on scratch state. */
export const DRILL_COMMAND = 'uv run stonks halts drill';

/** A limit's value in words: "Off" for an empty limit. */
export function limitValue(line: Pick<LimitLineView, 'value'>): string {
  const v = line.value;
  if (v === null || v === undefined) return t('Off');
  if (typeof v === 'boolean') return v ? t('On') : t('Off');
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

/** How many halts tripped this quarter, by kind: "2 drawdown, 1 stop trading". */
export function tripSummary(view: Pick<ControlsReviewView, 'trips'>): string {
  if (!view.trips.length) return t('No halt tripped this quarter.');
  const counts = new Map<string, number>();
  for (const trip of view.trips) counts.set(trip.kind, (counts.get(trip.kind) ?? 0) + 1);
  return [...counts.entries()].map(([k, n]) => `${n} ${kindWord(k)}`).join(', ');
}

/** The newest restore test in words: "Passed, 6 Dec 2026, in 3 min" (REQ-OPS-XC-11). */
export function restoreSummary(
  view: Pick<ControlsReviewView, 'last_restore'>,
  when: (iso: string) => string,
): string {
  const r = view.last_restore;
  if (!r) return t('Never run.');
  const minutes = Math.max(1, Math.round(r.duration_seconds / 60));
  const result = r.ok ? t('Passed') : t('Failed');
  return t('{result}, {when}, in {minutes} min', { result, when: when(r.ran_at), minutes });
}

/** One real-money portfolio's quarter in words: orders, rejects and what the soak found. */
export function bookSummary(book: SoakLineView): string {
  const counts = t('Orders: {orders}, rejected: {rejected}', {
    orders: book.orders,
    rejected: book.rejected,
  });
  return book.findings.length ? `${counts}. ${book.findings.join('. ')}` : counts;
}

/** A halt kind in the console language; the raw kind in English, as before. */
function kindWord(kind: string): string {
  const label = HALT_KIND_LABEL[kind as keyof typeof HALT_KIND_LABEL];
  const words = label ? t(label) : null;
  return words && words !== label ? words.toLowerCase() : kind.replace(/_/g, ' ');
}

/**
 * The quarterly controls review (PORT8) for admins: every risk limit in
 * force with its last change, the halts that tripped this quarter, the kill
 * switch drill, and the sign-off. Nothing blocks while it is late; the
 * reminder is only a notification.
 */
@Component({
  selector: 'app-controls-review-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    StatusPill,
    LoadingState,
    ErrorState,
    PermissionNote,
    CopyButton,
    TranslatePipe,
  ],
  template: `
    <section class="page-section" aria-labelledby="review-title">
      <div class="section-head">
        <h2 id="review-title">{{ 'Controls review' | t }}</h2>
        @if (review.hasValue()) {
          @if (review.value().signed_off; as done) {
            <app-status-pill status="pass" tone="positive" [label]="'Signed off' | t" />
          } @else {
            <app-status-pill status="warn" tone="warn" [label]="'Due' | t" />
          }
        }
      </div>
      @if (review.error(); as err) {
        <app-error-state
          [title]="'Could not load the review' | t"
          [error]="err"
          (retry)="review.reload()"
        />
      } @else if (!review.hasValue()) {
        <app-loading-state [label]="'Loading the controls review' | t" [rows]="2" />
      } @else {
        @let r = review.value();
        <p class="intro">
          {{
            'Once a quarter: check every limit and its last change, the halts that tripped, the restore test and each real-money portfolio, and run the Stop trading drill. Then sign it off. Nothing is blocked while it waits.'
              | t
          }}
        </p>
        <p class="muted">
          {{ r.quarter }}: {{ '{from} to {to}' | t: { from: day(r.starts), to: day(r.ends) } }}
        </p>
        <details class="limits">
          <summary>{{ 'Limits in force ({n})' | t: { n: r.limits.length } }}</summary>
          <ul class="limit-list" [attr.aria-label]="'Limits in force' | t">
            @for (l of r.limits; track l.key) {
              <li>
                <strong>{{ l.label | t }}</strong>
                <span class="num">{{ value(l) }}</span>
                @if (l.updated_at) {
                  <span class="muted limit-change">{{
                    'Changed {when}: {reason}'
                      | t: { when: when(l.updated_at), reason: l.reason ?? '' }
                  }}</span>
                } @else {
                  <span class="muted limit-change">{{ 'From the config file.' | t }}</span>
                }
              </li>
            }
          </ul>
        </details>
        <dl class="review-facts">
          <div>
            <dt>{{ 'Halts this quarter' | t }}</dt>
            <dd>{{ trips(r) }}</dd>
          </div>
          <div>
            <dt>{{ 'Stop trading drill' | t }}</dt>
            <dd>
              @if (r.last_drill; as d) {
                {{ d.passed ? ('Passed' | t) : ('Failed' | t) }}, {{ when(d.ran_at) }}
              } @else {
                {{ 'Never run.' | t }}
              }
              @if (!r.drill_current) {
                <span class="drill-run">
                  {{ 'Run' | t }} <code>{{ drill }}</code>
                  <app-copy-button [text]="drill" [label]="'drill command' | t" />
                </span>
              }
            </dd>
          </div>
          <div>
            <dt>{{ 'Restore test' | t }}</dt>
            <dd>
              {{ restore(r) }}
              @if (!r.restore_current) {
                <span class="muted">{{ 'None passed in the last three months.' | t }}</span>
              }
            </dd>
          </div>
          <div>
            <dt>{{ 'Real-money portfolios' | t }}</dt>
            <dd>
              @if (r.live_books.length) {
                <ul class="book-list">
                  @for (b of r.live_books; track b.portfolio_id) {
                    <li>
                      <strong>{{ b.name }}</strong> {{ book(b) }}
                    </li>
                  }
                </ul>
              } @else {
                {{ 'No portfolio trades real money.' | t }}
              }
            </dd>
          </div>
          @if (r.signed_off; as done) {
            <div>
              <dt>{{ 'Signed off' | t }}</dt>
              <dd>{{ when(done.signed_off_at) }}{{ done.notes ? ': ' + done.notes : '' }}</dd>
            </div>
          }
        </dl>
        @if (!r.signed_off) {
          <form class="review-form" novalidate (submit)="$event.preventDefault(); signOff()">
            <div class="field">
              <label for="review-notes">{{ 'Notes' | t }}</label>
              <textarea
                id="review-notes"
                class="input"
                rows="2"
                maxlength="2000"
                [value]="notes()"
                (input)="notes.set($any($event.target).value)"
              ></textarea>
            </div>
            <div class="review-actions">
              <button
                type="submit"
                class="btn btn-primary"
                [disabled]="!session.can('operations.run')"
                [appBusy]="busy()"
              >
                {{ 'Sign off the review' | t }}
              </button>
              <app-permission-note permission="operations.run" />
            </div>
          </form>
        }
      }
    </section>
  `,
  styles: `
    .intro {
      max-width: var(--measure);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .limit-list {
      display: grid;
      margin: var(--space-2) 0 0;
      padding: 0;
      list-style: none;
    }
    .limit-list li {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1) var(--space-3);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
    }
    .limit-change {
      flex-basis: 100%;
      font-size: var(--text-xs);
    }
    .limits summary {
      min-height: var(--touch-min);
      cursor: pointer;
    }
    .review-facts {
      display: grid;
      gap: var(--space-2);
      margin: var(--space-3) 0;
    }
    .review-facts dt {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .review-facts dd {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .book-list {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .drill-run {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      margin-inline-start: var(--space-2);
    }
    .review-form {
      display: grid;
      gap: var(--space-3);
      max-width: 40rem;
    }
    .review-actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .review-actions .btn {
      min-height: var(--touch-min);
    }
  `,
})
export class ControlsReviewCard {
  private readonly api = inject(ControlsReviewService);
  private readonly toasts = inject(ToastService);
  protected readonly session = inject(SessionService);

  protected readonly review = resource({ loader: () => this.api.get() });

  constructor() {
    // It stands on the first screen: hold that until this has answered (REQ-UX-PAGE-8).
    inject(FirstView, { optional: true })?.wait(this.review);
  }
  protected readonly notes = signal('');
  protected readonly busy = signal(false);
  protected readonly drill = DRILL_COMMAND;
  protected readonly value = limitValue;
  protected readonly trips = tripSummary;
  protected readonly book = bookSummary;
  protected readonly due = computed(() => this.review.hasValue() && this.review.value().due);

  protected day(iso: string): string {
    return formatDate(iso);
  }

  protected when(iso: string): string {
    return formatDateTime(iso);
  }

  protected restore(view: ControlsReviewView): string {
    return restoreSummary(view, formatDateTime);
  }

  async signOff(): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      const view = await this.api.signOff({ notes: this.notes().trim() });
      this.review.set(view);
      this.notes.set('');
      this.toasts.success(
        t('Signed off the controls review for {quarter}.', { quarter: view.quarter }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
