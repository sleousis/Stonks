import { ChangeDetectionStrategy, Component, inject, resource } from '@angular/core';

import type { ServiceLevelView } from '../../api/models';
import { ServiceLevelsService } from '../../api/service-levels.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { keeping } from '../../shared/keep-resource';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { PageHeader } from '../../shared/ui/page-header';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { type PillTone, StatusPill } from '../../shared/ui/status-pill';
import { HealthTabs } from './health-tabs';

const STATE: Record<ServiceLevelView['state'], { label: string; tone: PillTone }> = {
  met: { label: msg('Target met'), tone: 'positive' },
  below: { label: msg('Under target'), tone: 'warn' },
  spent: { label: msg('Budget spent'), tone: 'negative' },
  no_data: { label: msg('No data yet'), tone: 'neutral' },
  off: { label: msg('Off'), tone: 'neutral' },
};

const NAMES: Record<string, string> = {
  tick_on_time: msg('Trading run on time'),
  ingest_on_time: msg('Price update on time'),
  api_availability: msg('App available in market hours'),
  alert_delivery: msg('Alerts sent in time'),
};

/** A share in percent, rounded down so a missed target never reads as met. */
export function sharePct(share: number, digits = 2): string {
  const scale = 10 ** digits;
  return `${Math.floor(share * 100 * scale + 1e-6) / scale} %`;
}

/** What the result is made of: "27 of 28 sessions". */
export function countWords(v: ServiceLevelView): string {
  const n = { good: whole(v.good), total: whole(v.total) };
  if (v.unit === 'sessions') return t('{good} of {total} sessions', n);
  if (v.unit === 'minutes') return t('{good} of {total} minutes', n);
  return t('{good} of {total} alerts', n);
}

/** The quarter's error budget in one line. */
export function budgetWords(v: ServiceLevelView): string {
  const n = { missed: figure(v.budget_missed), allowed: figure(v.budget_allowed) };
  if (v.unit === 'sessions') return t('{missed} missed, {allowed} allowed', n);
  if (v.unit === 'minutes') return t('{missed} minutes missed, {allowed} allowed', n);
  return t('{missed} late or lost, {allowed} allowed', n);
}

const whole = (n: number) => Math.floor(n).toLocaleString('en-US');
const figure = (n: number) => n.toLocaleString('en-US', { maximumFractionDigits: n < 10 ? 1 : 0 });

/**
 * System > Dashboard > Service levels, for admins (REQ-OPS-OBS-9): each
 * written target with its 28-day result and how much of the quarter's error
 * budget is used. Read only. A missed target warns, it never blocks a
 * release or a trade.
 */
@Component({
  selector: 'app-service-levels-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    RefreshNote,
    PageHeader,
    HealthTabs,
    UpdatedAgo,
    StatusPill,
    LoadingState,
    ErrorState,
    TranslatePipe,
  ],
  template: `
    <app-page-header
      [title]="'Dashboard' | t"
      [description]="'What this server promises, and how it did. A missed target only warns.' | t"
    >
      <app-updated-ago [at]="auto.updatedAt()" />
    </app-page-header>
    @if (auto.stale()) {
      <app-refresh-note [at]="auto.updatedAt()" (retry)="auto.refresh()" />
    }
    <app-health-tabs />

    @if (board.error(); as err) {
      <app-error-state
        [title]="'Could not load the service levels' | t"
        [error]="err"
        (retry)="board.reload()"
      />
    } @else if (!board.hasValue()) {
      <app-loading-state [label]="'Reading the service levels' | t" [rows]="4" />
    } @else {
      @let b = board.value();
      <section class="page-section" aria-labelledby="levels-title">
        <div class="section-head">
          <h2 id="levels-title">{{ 'Last {days} days' | t: { days: b.window_days } }}</h2>
        </div>
        <ul class="levels">
          @for (v of b.levels; track v.key) {
            <li [attr.data-state]="v.state">
              <div class="what">
                <h3>{{ name(v) }}</h3>
                <p>{{ v.promise }}</p>
              </div>
              <app-status-pill
                [status]="v.state"
                [tone]="states[v.state].tone"
                [label]="states[v.state].label | t"
              />
              <dl>
                <div>
                  <dt>{{ 'Target' | t }}</dt>
                  <dd class="num">{{ pct(v.objective) }}</dd>
                </div>
                @if (v.result !== null) {
                  <div>
                    <dt>{{ 'Result' | t }}</dt>
                    <dd>
                      <span class="num">{{ pct(v.result) }}</span>
                      <span class="detail">{{ count(v) }}</span>
                    </dd>
                  </div>
                }
                @if (v.budget_used !== null) {
                  <div>
                    <dt>{{ 'Error budget, {quarter}' | t: { quarter: b.quarter } }}</dt>
                    <dd>
                      <span class="num">{{ used(v.budget_used) }}</span>
                      <span class="detail">{{ budget(v) }}</span>
                    </dd>
                  </div>
                }
              </dl>
            </li>
          }
        </ul>
        <p class="hint">
          {{
            'The error budget is how many misses the target leaves room for in a quarter. Time the server was off counts as a miss.'
              | t
          }}
        </p>
      </section>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;

    .levels {
      margin: 0;
      padding: 0;
      border-top: 2px solid var(--rule-strong);
      list-style: none;

      li {
        display: grid;
        grid-template-columns: minmax(0, 1fr) auto;
        gap: var(--space-3) var(--space-4);
        align-items: start;
        padding: var(--space-4) 0;
        border-bottom: 1px solid var(--rule);
      }
      @include bp.from-tablet {
        li {
          grid-template-columns: minmax(0, 18rem) 9rem minmax(0, 1fr);
        }
      }
    }
    h3 {
      margin: 0;
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
    }
    .what p {
      margin: 2px 0 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
    dl {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(8.5rem, 1fr));
      gap: var(--space-3) var(--space-4);
      margin: 0;
      @include bp.phone {
        grid-column: 1 / -1;
      }
    }
    dt,
    .detail {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    dd {
      margin: 2px 0 0;
    }
    .detail {
      display: block;
      margin-top: 2px;
    }
    .hint {
      max-width: 65ch;
      margin-top: var(--space-3);
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class ServiceLevelsPage {
  private readonly api = inject(ServiceLevelsService);

  protected readonly states = STATE;
  protected readonly pct = sharePct;
  protected readonly count = countWords;
  protected readonly budget = budgetWords;

  protected readonly board = keeping(resource({ loader: () => this.api.board() }));
  protected readonly auto = autoRefresh(() => [this.board]);

  protected name(v: ServiceLevelView): string {
    return NAMES[v.key] ? t(NAMES[v.key]) : v.name;
  }

  /** "120 % used": rounded up, so a spent budget never reads as 100 %. */
  protected used(share: number): string {
    return t('{pct} % used', { pct: Math.ceil(share * 100 - 1e-6) });
  }
}
