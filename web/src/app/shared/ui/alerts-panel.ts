import { ChangeDetectionStrategy, Component, inject, input, resource, signal } from '@angular/core';

import { AlertsService } from '../../api/alerts.service';
import { formatAgo, formatDateTime } from '../../core/format/format';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PrivateTextPipe } from '../../core/privacy/private-text.pipe';
import { keepLatest } from './data-table/keep-latest';
import { EmptyState, ErrorState, LoadingState } from './states';
import { type PillTone, StatusPill } from './status-pill';
import { BusyButton } from './busy-button';

const LEVELS: Record<string, { tone: PillTone; label: string }> = {
  info: { tone: 'info', label: msg('Info') },
  warning: { tone: 'warn', label: msg('Warning') },
  warn: { tone: 'warn', label: msg('Warning') },
  error: { tone: 'negative', label: msg('Error') },
  critical: { tone: 'negative', label: msg('Critical') },
};

/** Tone (shape and colour) and word for an alert or notification level. */
export function levelPill(level: string | null | undefined): { tone: PillTone; label: string } {
  const key = (level ?? '').toLowerCase();
  return (
    LEVELS[key] ?? {
      tone: 'neutral',
      label: key ? key[0].toUpperCase() + key.slice(1) : msg('Info'),
    }
  );
}

/** Operational alerts only. Signals and price alerts stay on Notifications. */
const SYSTEM_CATEGORIES: ('system' | 'risk')[] = ['system', 'risk'];

/**
 * Recent system alerts (data gaps, failed runs, broker trouble), newest
 * first, one server page at a time. The shown page stays, dimmed, while the
 * next one loads. Made for the Health page, whose Refresh calls `reload()`:
 *
 *   <app-alerts-panel />
 */
@Component({
  selector: 'app-alerts-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    StatusPill,
    LoadingState,
    EmptyState,
    ErrorState,
    TranslatePipe,
    PrivateTextPipe,
  ],
  template: `
    <section class="panel" aria-labelledby="alerts-title">
      <div class="panel-head">
        <h2 id="alerts-title">{{ 'System alerts' | t }}</h2>
      </div>
      @let page = shown();
      @if (alerts.error(); as err) {
        <app-error-state
          [title]="'Could not load alerts' | t"
          [error]="err"
          (retry)="alerts.reload()"
        />
      } @else if (!page) {
        <app-loading-state [label]="'Loading alerts' | t" [rows]="4" />
      } @else if (page.items.length === 0) {
        <app-empty-state
          tone="good"
          compact
          [title]="'No system alerts' | t"
          [message]="
            'Problems the server notices, like missing data, a failed run or a broker it cannot reach, show here.'
              | t
          "
        />
      } @else {
        <ul class="alerts" [attr.aria-busy]="alerts.isLoading()" [class.busy]="alerts.isLoading()">
          @for (a of page.items; track a.id) {
            <li>
              <div class="top">
                <app-status-pill
                  [status]="a.level"
                  [tone]="pill(a.level).tone"
                  [label]="pill(a.level).label"
                />
                <time
                  class="when muted"
                  [attr.datetime]="a.created_at"
                  [title]="exact(a.created_at)"
                >
                  {{ ago(a.created_at) }}
                </time>
              </div>
              <p class="title">{{ a.title | privateText }}</p>
              @if (a.message) {
                <p class="message">{{ a.message | privateText }}</p>
              }
            </li>
          }
        </ul>
        @if (page.total > page.items.length) {
          <nav class="pager" [attr.aria-label]="'Alert pages' | t">
            <button
              type="button"
              class="btn"
              [disabled]="page.offset === 0"
              [appBusy]="alerts.isLoading()"
              (click)="offset.set(max(0, page.offset - limit()))"
            >
              {{ 'Newer' | t }}
            </button>
            <span class="muted range">{{
              '{from} to {to} of {total}'
                | t
                  : {
                      from: page.offset + 1,
                      to: page.offset + page.items.length,
                      total: page.total,
                    }
            }}</span>
            <button
              type="button"
              class="btn"
              [disabled]="page.offset + page.items.length >= page.total"
              [appBusy]="alerts.isLoading()"
              (click)="offset.set(page.offset + limit())"
            >
              {{ 'Older' | t }}
            </button>
          </nav>
        }
      }
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .alerts {
      margin: 0;
      padding: 0;
      list-style: none;
      transition: opacity var(--dur) var(--ease-out);
    }
    .alerts.busy {
      opacity: 0.55;
    }
    .alerts li {
      display: grid;
      gap: var(--space-1);
      padding: var(--space-3) var(--space-4);
      border-bottom: 1px solid var(--rule);
      min-width: 0;
    }
    .top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
    }
    .when {
      font-size: var(--text-xs);
      white-space: nowrap;
    }
    .title {
      font-weight: var(--weight-medium);
      overflow-wrap: anywhere;
    }
    .message {
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .pager {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
      padding: var(--space-3) var(--space-4);
    }
    .range {
      font-size: var(--text-sm);
    }
  `,
})
export class AlertsPanel {
  private readonly api = inject(AlertsService);

  /** Alerts per page. */
  readonly limit = input(20);
  protected readonly offset = signal(0);
  protected readonly alerts = resource({
    params: () => ({ limit: this.limit(), offset: this.offset(), category: SYSTEM_CATEGORIES }),
    loader: ({ params }) => this.api.list(params),
  });
  /** The last loaded page stays on screen while the next one loads. */
  protected readonly shown = keepLatest(this.alerts);
  protected readonly max = Math.max;
  protected readonly pill = levelPill;

  /** Load the current page again (the Health page's Refresh). */
  reload(): void {
    this.alerts.reload();
  }

  protected ago(value: string): string {
    return formatAgo(value);
  }

  protected exact(value: string): string {
    return formatDateTime(value);
  }
}
