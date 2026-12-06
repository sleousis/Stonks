import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import { ControlsReviewService } from '../../api/controls-review.service';
import type { ControlsReviewView, LimitLineView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, formatDateTime } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { CopyButton } from '../../shared/ui/copy-button';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';

/** The command that runs the kill switch drill on scratch state. */
export const DRILL_COMMAND = 'uv run stonks halts drill';

/** A limit's value in words: "Off" for an empty limit. */
export function limitValue(line: Pick<LimitLineView, 'value'>): string {
  const v = line.value;
  if (v === null || v === undefined) return 'Off';
  if (typeof v === 'boolean') return v ? 'On' : 'Off';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

/** How many halts tripped this quarter, by kind: "2 drawdown, 1 stop trading". */
export function tripSummary(view: Pick<ControlsReviewView, 'trips'>): string {
  if (!view.trips.length) return 'No halt tripped this quarter.';
  const counts = new Map<string, number>();
  for (const t of view.trips) counts.set(t.kind, (counts.get(t.kind) ?? 0) + 1);
  return [...counts.entries()].map(([k, n]) => `${n} ${k.replace(/_/g, ' ')}`).join(', ');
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
  imports: [StatusPill, LoadingState, ErrorState, PermissionNote, CopyButton],
  template: `
    <section class="page-section" aria-labelledby="review-title">
      <div class="section-head">
        <h2 id="review-title">Controls review</h2>
        @if (review.hasValue()) {
          @if (review.value().signed_off; as done) {
            <app-status-pill status="pass" tone="positive" label="Signed off" />
          } @else {
            <app-status-pill status="warn" tone="warn" label="Due" />
          }
        }
      </div>
      @if (review.error(); as err) {
        <app-error-state
          title="Could not load the review"
          [error]="err"
          (retry)="review.reload()"
        />
      } @else if (!review.hasValue()) {
        <app-loading-state label="Loading the controls review" [rows]="2" />
      } @else {
        @let r = review.value();
        <p class="intro">
          Once a quarter: check every limit and its last change, the halts that tripped, and run the
          Stop trading drill. Then sign it off. Nothing is blocked while it waits.
        </p>
        <p class="muted">{{ r.quarter }}: {{ day(r.starts) }} to {{ day(r.ends) }}</p>
        <details class="limits">
          <summary>Limits in force ({{ r.limits.length }})</summary>
          <ul class="limit-list" aria-label="Limits in force">
            @for (l of r.limits; track l.key) {
              <li>
                <strong>{{ l.label }}</strong>
                <span class="num">{{ value(l) }}</span>
                @if (l.updated_at) {
                  <span class="muted limit-change"
                    >Changed {{ when(l.updated_at) }}: {{ l.reason }}</span
                  >
                } @else {
                  <span class="muted limit-change">From the config file.</span>
                }
              </li>
            }
          </ul>
        </details>
        <dl class="review-facts">
          <div>
            <dt>Halts this quarter</dt>
            <dd>{{ trips(r) }}</dd>
          </div>
          <div>
            <dt>Stop trading drill</dt>
            <dd>
              @if (r.last_drill; as d) {
                {{ d.passed ? 'Passed' : 'Failed' }}, {{ when(d.ran_at) }}
              } @else {
                Never run.
              }
              @if (!r.drill_current) {
                <span class="drill-run">
                  Run <code>{{ drill }}</code>
                  <app-copy-button [text]="drill" label="drill command" />
                </span>
              }
            </dd>
          </div>
          @if (r.signed_off; as done) {
            <div>
              <dt>Signed off</dt>
              <dd>{{ when(done.signed_off_at) }}{{ done.notes ? ': ' + done.notes : '' }}</dd>
            </div>
          }
        </dl>
        @if (!r.signed_off) {
          <form class="review-form" novalidate (submit)="$event.preventDefault(); signOff()">
            <div class="field">
              <label for="review-notes">Notes</label>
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
                [disabled]="busy() || !session.can('operations.run')"
              >
                Sign off the review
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
      max-width: 68ch;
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
  protected readonly notes = signal('');
  protected readonly busy = signal(false);
  protected readonly drill = DRILL_COMMAND;
  protected readonly value = limitValue;
  protected readonly trips = tripSummary;
  protected readonly due = computed(() => this.review.hasValue() && this.review.value().due);

  protected day(iso: string): string {
    return formatDate(iso);
  }

  protected when(iso: string): string {
    return formatDateTime(iso);
  }

  async signOff(): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      const view = await this.api.signOff({ notes: this.notes().trim() });
      this.review.set(view);
      this.notes.set('');
      this.toasts.success(`Signed off the controls review for ${view.quarter}.`);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
