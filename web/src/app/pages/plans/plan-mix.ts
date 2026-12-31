import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { BusyButton } from '../../shared/ui/busy-button';
import type { PlanLineView, PlanRebalanceView, PlanView } from '../../api/models';
import { PlansService } from '../../api/plans.service';
import { formatMoney, formatPercent } from '../../core/format/format';
import { errorMessage } from '../../core/http/api-error';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { bandPoints } from './plan-text';
import { tradeText } from '../orders/rebalance.page';

/**
 * The mix the plan holds beside the mix it aims at (REQ-LEAD-BUY-6). Past
 * the band the trader set it suggests a full rebalance and works out its
 * trades, cost and tax on request. It never sells anything: the trades open
 * in the rebalancing planner, or are done by hand at the person's broker.
 */
@Component({
  selector: 'app-plan-mix',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, RouterLink, TranslatePipe],
  template: `
    @if (plan().drift; as d) {
      <ul class="weights" [attr.aria-label]="'The mix now beside its target' | t">
        @for (w of d.weights; track w.ticker) {
          <li [class.off]="far(w.target, w.now)">
            <span class="ticker">{{ w.ticker }}</span>
            <span class="track" aria-hidden="true">
              <span class="now" [style.inline-size.%]="w.now * 100"></span>
              <span class="target" [style.inset-inline-start.%]="w.target * 100"></span>
            </span>
            <span class="num-text figures">
              {{ t('{now} now, target {target}', { now: pct(w.now), target: pct(w.target) }) }}
            </span>
          </li>
        }
      </ul>
      @if (d.suggest) {
        <div class="callout suggest" role="note">
          <p class="callout-title">{{ 'The mix has drifted' | t }}</p>
          <p>
            {{
              t(
                'The largest gap is {gap} percentage points, past your {band}. New money pulls it back slowly. A full rebalance does it at once, and it sells.',
                { gap: points(d.largest), band: band() }
              )
            }}
          </p>
          <button type="button" class="btn" [appBusy]="loading()" (click)="work()">
            {{ loading() ? ('Working it out…' | t) : ('See the trades, cost and tax' | t) }}
          </button>
        </div>
      } @else {
        <p class="hint">
          {{
            t('Within your {band} percentage points. The next date buys what is furthest below.', {
              band: band(),
            })
          }}
        </p>
      }
      @if (failed(); as why) {
        <p class="callout" data-tone="warn" role="alert">{{ why }}</p>
      }
      @if (found(); as r) {
        <div class="trades" aria-live="polite">
          <h3>{{ 'A full rebalance' | t }}</h3>
          <ul class="orders">
            @for (l of moves(r); track l.ticker) {
              <li>
                <span class="ticker">{{ l.ticker }}</span>
                <span class="num">{{ trade(l) }}</span>
                <span class="num muted">{{ cash(l.value) }}</span>
              </li>
            } @empty {
              <li>{{ 'No whole share would bring it closer.' | t }}</li>
            }
          </ul>
          <dl class="sums">
            <div>
              <dt>{{ 'Cost' | t }}</dt>
              <dd class="num">{{ cash(r.trades.total_cost) }}</dd>
            </div>
            <div>
              <dt>{{ 'Gain that counts for tax' | t }}</dt>
              <dd [class.num]="r.tax_known">
                {{ r.tax_known ? cash(gain(r)) : ('Not known for shares you bought yourself' | t) }}
              </dd>
            </div>
            @if (r.tax_known && r.trades.tax_total !== null) {
              <div>
                <dt>{{ 'Estimated tax' | t }}</dt>
                <dd class="num">{{ cash(r.trades.tax_total) }}</dd>
              </div>
            }
            <div>
              <dt>{{ 'Largest gap after, in percentage points' | t }}</dt>
              <dd class="num">{{ points(r.trades.max_drift_after) }}</dd>
            </div>
          </dl>
          <p class="hint">
            {{ 'Nothing is ordered. A plan never sells by itself.' | t }}
            @if (targets(r); as targets) {
              <a
                class="text-link"
                routerLink="/orders/rebalance"
                [queryParams]="{ targets }"
                (click)="ctx.select(r.trades.portfolio_id)"
                >{{ 'Open it in the rebalancing planner' | t }}</a
              >
              {{ 'There you can add your tax rates to see the tax too.' | t }}
            } @else if (plan().next_book === 'own') {
              {{ 'Make these trades at your own broker if you want them.' | t }}
            }
          </p>
        </div>
      }
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-4);
      grid-template-columns: minmax(0, 1fr);
      min-width: 0;
    }
    ul {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .weights li {
      display: grid;
      grid-template-columns: minmax(7rem, 10rem) minmax(4rem, 1fr) auto;
      align-items: center;
      gap: var(--space-1) var(--space-3);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
    }
    /* What it holds as a bar, its target as a mark across it. */
    .track {
      position: relative;
      height: 8px;
      border-radius: var(--r-pill);
      background: var(--sunk);
    }
    .now {
      position: absolute;
      inset: 0 auto 0 0;
      max-width: 100%;
      border-radius: var(--r-pill);
      background: var(--ink-2);
    }
    .off .now {
      background: var(--warn);
    }
    .target {
      position: absolute;
      top: -4px;
      width: 2px;
      height: 16px;
      margin-left: -1px;
      background: var(--ink);
    }
    .figures {
      font-size: var(--text-sm);
      text-align: right;
    }
    .off .figures {
      color: var(--warn);
    }
    @include bp.phone {
      .weights li {
        grid-template-columns: minmax(0, 1fr) auto;
      }
      .track {
        grid-column: 1 / -1;
        grid-row: 2;
        margin-block: var(--space-1);
      }
    }
    .suggest .btn {
      margin-top: var(--space-3);
    }
    .trades {
      display: grid;
      gap: var(--space-3);
    }
    h3 {
      margin: 0;
      font-size: var(--text-md);
    }
    .orders li {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-1) var(--space-4);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
    }
    .orders .ticker {
      min-width: 7rem;
    }
    .sums {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-3) var(--space-7);
      margin: 0;
    }
    dt {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    dd {
      margin: 0;
    }
    .hint {
      margin: 0;
      max-width: var(--measure);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
  `,
})
export class PlanMix {
  private readonly api = inject(PlansService);
  protected readonly ctx = inject(PortfolioContextService);

  readonly plan = input.required<PlanView>();

  protected readonly t = t;
  protected readonly loading = signal(false);
  protected readonly failed = signal<string | null>(null);
  /** The trades worked out for the plan as it is shown; a changed plan drops them. */
  protected readonly found = linkedSignal<PlanView, PlanRebalanceView | null>({
    source: () => this.plan(),
    computation: () => null,
  });
  protected readonly band = computed(() => bandPoints(this.plan().terms));

  protected readonly pct = (v: number) => formatPercent(v, { digits: 1 });
  protected readonly points = (v: number) => Math.round(v * 1000) / 10;
  protected readonly cash = (v: number | null | undefined) =>
    formatMoney(v, { currency: this.plan().terms.currency });
  protected readonly trade = tradeText;
  protected readonly moves = (r: PlanRebalanceView): PlanLineView[] =>
    r.trades.lines.filter((l) => l.side);
  /** The gain the sells would realise, tax lot by tax lot. */
  protected readonly gain = (r: PlanRebalanceView) =>
    r.trades.lines.reduce((sum, l) => sum + (l.tax?.gain ?? 0), 0);

  protected far(target: number, now: number): boolean {
    return Math.abs(target - now) > (this.plan().terms.drift_band ?? 0.05) + 1e-9;
  }

  /**
   * The targets for the planner's address: "VWCE.XETRA:80,EUNA.XETRA:20".
   * Null for shares bought by hand, and for a book the picker cannot show.
   */
  protected targets(r: PlanRebalanceView): string | null {
    if (!this.ctx.options().some((p) => p.id === r.trades.portfolio_id)) return null;
    const found = Object.entries(r.targets ?? {});
    return found.length
      ? found.map(([ticker, w]) => `${ticker}:${Math.round(w * 1e4) / 100}`).join(',')
      : null;
  }

  constructor() {
    void this.ctx.load();
  }

  protected async work(): Promise<void> {
    this.loading.set(true);
    this.failed.set(null);
    try {
      this.found.set(await this.api.rebalance(this.plan().id));
    } catch (e) {
      this.failed.set(errorMessage(e));
    } finally {
      this.loading.set(false);
    }
  }
}
