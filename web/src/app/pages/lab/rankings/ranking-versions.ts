import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';

import type {
  FactorView,
  RankingHistoryView,
  RankingUseView,
  RankingVersionView,
} from '../../../api/models';
import { formatDate, formatNumber } from '../../../core/format/format';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { strategyDisplayName } from '../../../shared/strategy-names';
import { BusyButton } from '../../../shared/ui/busy-button';
import { StatusPill } from '../../../shared/ui/status-pill';
import { fromSpec, leafName, leaves } from './ranking-tree';

interface VersionRow {
  view: RankingVersionView;
  current: boolean;
  factors: string;
  held: RankingUseView[];
}

/**
 * Every version of a ranking and the strategies that hold one. A strategy
 * keeps the version it was tested with, so an edit never changes it
 * (REQ-LEAD-RANK-6). An older version can be brought back as a new one.
 */
@Component({
  selector: 'app-ranking-versions',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, RouterLink, StatusPill, TranslatePipe],
  template: `
    @if (behind(); as n) {
      <p class="callout note" data-tone="neutral">
        {{
          n === 1
            ? ('1 strategy still uses an older version. It changes only when you test the new version as a strategy and put that on trial.'
              | t)
            : ('{n} strategies still use an older version. They change only when you test the new version as a strategy and put that on trial.'
              | t: { n: count(n) })
        }}
      </p>
    }
    <ol class="versions">
      @for (r of rows(); track r.view.version) {
        <li>
          <div class="about">
            <p class="title">
              {{ 'Version {n}' | t: { n: r.view.version } }}
              @if (r.current) {
                <span class="tag">{{ 'Current' | t }}</span>
              }
              <span class="date">{{ date(r.view.created_at) }}</span>
            </p>
            <p class="factors">{{ r.factors }}</p>
            @if (r.held.length) {
              <ul class="held" [attr.aria-label]="'Strategies on this version' | t">
                @for (u of r.held; track u.strategy_id) {
                  <li>
                    <a [routerLink]="['/strategies', u.strategy_id]">{{ strategy(u) }}</a>
                    <app-status-pill [status]="u.status" />
                  </li>
                }
              </ul>
            }
          </div>
          @if (!r.current && canEdit()) {
            <button
              type="button"
              class="btn btn-compact"
              [appBusy]="busy()"
              [attr.aria-label]="'Bring back version {n}' | t: { n: r.view.version }"
              (click)="restore.emit(r.view)"
            >
              {{ 'Bring back' | t }}
            </button>
          }
        </li>
      }
    </ol>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    p {
      margin: 0;
    }
    .versions,
    .held {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .versions > li {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: var(--space-4);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    .about {
      display: grid;
      gap: var(--space-1);
      min-width: 0;
    }
    .title {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-1) var(--space-2);
      font-weight: var(--weight-semibold);
    }
    .date,
    .factors {
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-regular);
    }
    .factors {
      max-width: var(--measure);
      overflow-wrap: anywhere;
    }
    .tag {
      padding: 0 var(--space-2);
      border: 1px solid var(--rule);
      border-radius: var(--r-tag);
      color: var(--ink-2);
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
    }
    .held {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2) var(--space-5);
      li {
        display: inline-flex;
        align-items: center;
        gap: var(--space-2);
      }
      a {
        display: inline-flex;
        align-items: center;
        min-height: 24px;
        @include bp.phone {
          min-height: var(--touch-min);
        }
      }
    }
    .btn-compact {
      flex: none;
      @include bp.phone {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class RankingVersions {
  readonly history = input.required<RankingHistoryView>();
  readonly catalog = input<ReadonlyMap<string, FactorView>>(new Map());
  readonly canEdit = input(false);
  readonly busy = input(false);
  readonly restore = output<RankingVersionView>();

  protected readonly rows = computed<VersionRow[]>(() => {
    const h = this.history();
    return h.versions.map((view) => ({
      view,
      current: view.version === h.current,
      factors: this.words(view),
      held: h.used_by.filter((u) => u.version === view.version),
    }));
  });
  /** Strategies in use that hold an older version than the current one. */
  protected readonly behind = computed(() => {
    const h = this.history();
    return h.used_by.filter((u) => u.version < h.current && u.status !== 'retired').length;
  });

  protected readonly date = formatDate;
  protected readonly count = (n: number) => formatNumber(n, { digits: 0 });

  protected strategy(u: RankingUseView): string {
    return strategyDisplayName(u.strategy_id, { name: u.strategy_name });
  }

  private words(view: RankingVersionView): string {
    const names = leaves(fromSpec(view.spec)).map((l) =>
      t('{name} × {weight}', {
        name: leafName(l.factor, this.catalog()),
        weight: formatNumber(l.weight),
      }),
    );
    const shown = names.slice(0, 6).join(', ');
    return names.length > 6 ? t('{shown} and {n} more', { shown, n: names.length - 6 }) : shown;
  }
}
