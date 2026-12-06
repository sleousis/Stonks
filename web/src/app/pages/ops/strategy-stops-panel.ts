import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import { HaltsService } from '../../api/halts.service';
import type { StrategyStopView, SubscriptionView } from '../../api/models';
import { SubscriptionsService } from '../../api/subscriptions.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDateTime } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { PermissionNote } from '../../shared/ui/permission-note';

/** Every portfolio of yours that follows the strategy. */
export const EVERY_PORTFOLIO = '';

/** The strategies a person may stop: their follows that place orders, one row per strategy. */
export function stoppableStrategies(
  follows: readonly SubscriptionView[],
): { id: string; name: string; portfolios: string[] }[] {
  const out = new Map<string, { id: string; name: string; portfolios: string[] }>();
  for (const f of follows) {
    if (!f.enabled || f.mode === 'notify' || !f.portfolio_id) continue;
    const row = out.get(f.strategy_id) ?? {
      id: f.strategy_id,
      name: f.strategy_name || f.strategy_id,
      portfolios: [],
    };
    if (!row.portfolios.includes(f.portfolio_id)) row.portfolios.push(f.portfolio_id);
    out.set(f.strategy_id, row);
  }
  return [...out.values()].sort((a, b) => a.name.localeCompare(b.name));
}

/**
 * Stop one strategy in your own portfolios (PORT5): it opens nothing new
 * there, and its exits and the positions it holds go on. Stopping a
 * strategy for everyone stays Retire, for admins. Resuming one on real
 * money asks for a fresh code.
 */
@Component({
  selector: 'app-strategy-stops-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ModeStamp, PermissionNote],
  template: `
    <section class="page-section" aria-labelledby="stops-title">
      <div class="section-head">
        <h2 id="stops-title">
          Stopped strategies
          @if (active().length) {
            <span class="count num">{{ active().length }}</span>
          }
        </h2>
      </div>
      <p class="intro">
        Stop one strategy in your own portfolios. It opens nothing new there; its exits and the
        positions it holds go on. Stopping a strategy for everyone is Retire, for admins.
      </p>
      @if (active().length) {
        <ul class="stop-list" aria-label="Stopped strategies">
          @for (s of active(); track s.id) {
            <li class="stop">
              <div class="stop-text">
                <p class="stop-title">
                  <strong>{{ strategyName(s.strategy_id) }}</strong>
                  <span class="muted">in {{ portfolioName(s.portfolio_id) }}</span>
                  <app-mode-stamp [live]="!!s.real_money" />
                </p>
                <p class="muted stop-facts">{{ s.reason }} · {{ when(s.stopped_at) }}</p>
              </div>
              <button
                type="button"
                class="btn"
                [class.btn-live]="!!s.real_money"
                [disabled]="busy()"
                (click)="resume(s)"
              >
                Resume
              </button>
            </li>
          }
        </ul>
      }
      @if (strategies().length) {
        <form class="stop-form" novalidate (submit)="$event.preventDefault(); stop()">
          <div class="field">
            <label for="stop-strategy">Strategy</label>
            <select
              id="stop-strategy"
              class="input"
              [value]="picked()"
              (change)="picked.set($any($event.target).value)"
            >
              @for (st of strategies(); track st.id) {
                <option [value]="st.id" [selected]="st.id === picked()">{{ st.name }}</option>
              }
            </select>
          </div>
          <div class="field">
            <label for="stop-where">Where</label>
            <select
              id="stop-where"
              class="input"
              [value]="where()"
              (change)="where.set($any($event.target).value)"
            >
              <option [value]="every">Every portfolio of mine that follows it</option>
              @for (p of pickedPortfolios(); track p) {
                <option [value]="p" [selected]="p === where()">{{ portfolioName(p) }}</option>
              }
            </select>
          </div>
          <div class="field">
            <label for="stop-reason">Reason</label>
            <input
              id="stop-reason"
              class="input"
              maxlength="500"
              [attr.aria-invalid]="tried() && !reason().trim()"
              [value]="reason()"
              (input)="reason.set($any($event.target).value)"
            />
          </div>
          <div class="stop-actions">
            <button
              type="submit"
              class="btn btn-danger"
              [disabled]="busy() || !session.can('killswitch.user')"
            >
              Stop this strategy
            </button>
            <app-permission-note permission="killswitch.user" />
          </div>
        </form>
      } @else if (!active().length) {
        <p class="quiet-line">You follow no strategy that places orders.</p>
      }
    </section>
  `,
  styles: `
    .intro {
      max-width: 68ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .stop-list {
      display: grid;
      gap: var(--space-2);
      margin: var(--space-3) 0;
      padding: 0;
      list-style: none;
    }
    .stop {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2) var(--space-4);
      padding: var(--space-3) var(--space-4);
      border: 1px solid var(--halt-rule);
      border-radius: var(--r-sheet);
      background: var(--down-soft);
    }
    .stop-text {
      display: grid;
      gap: var(--space-1);
      min-width: 0;
    }
    .stop-title {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      margin: 0;
      overflow-wrap: anywhere;
    }
    .stop-facts {
      margin: 0;
      font-size: var(--text-sm);
    }
    .stop-form {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr));
      gap: var(--space-3);
      align-items: end;
      margin-top: var(--space-3);
    }
    .stop-actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .stop-actions .btn,
    .stop .btn {
      min-height: var(--touch-min);
    }
  `,
})
export class StrategyStopsPanel {
  private readonly api = inject(HaltsService);
  private readonly follows = inject(SubscriptionsService);
  private readonly confirm = inject(ConfirmService);
  private readonly stepUp = inject(StepUpService);
  private readonly toasts = inject(ToastService);
  private readonly portfolios = inject(PortfolioContextService);
  protected readonly session = inject(SessionService);

  protected readonly every = EVERY_PORTFOLIO;
  protected readonly stops = resource({ loader: () => this.api.strategyStops(false, true) });
  private readonly subs = resource({ loader: () => this.follows.list() });
  protected readonly active = computed(() => (this.stops.hasValue() ? this.stops.value() : []));
  protected readonly strategies = computed(() =>
    stoppableStrategies(this.subs.hasValue() ? this.subs.value() : []),
  );
  protected readonly picked = linkedSignal(() => this.strategies()[0]?.id ?? '');
  protected readonly where = linkedSignal({
    source: this.picked,
    computation: () => EVERY_PORTFOLIO,
  });
  protected readonly pickedPortfolios = computed(
    () => this.strategies().find((s) => s.id === this.picked())?.portfolios ?? [],
  );
  protected readonly reason = signal('');
  protected readonly tried = signal(false);
  protected readonly busy = signal(false);

  protected strategyName(id: string): string {
    return this.strategies().find((s) => s.id === id)?.name ?? id;
  }

  protected portfolioName(id: string): string {
    return this.portfolios.options().find((p) => p.id === id)?.name ?? 'a portfolio of yours';
  }

  protected when(iso: string): string {
    return formatDateTime(iso);
  }

  async stop(): Promise<void> {
    this.tried.set(true);
    const strategy = this.picked();
    const reason = this.reason().trim();
    if (!strategy || !reason || this.busy()) return;
    const where = this.where();
    const ok = await this.confirm.confirm({
      title: `Stop ${this.strategyName(strategy)}?`,
      message: `It opens nothing new in ${
        where ? this.portfolioName(where) : 'every portfolio of yours that follows it'
      }. Its exits and the positions it holds go on.`,
      confirmLabel: 'Stop this strategy',
      tone: 'danger',
    });
    if (!ok) return;
    await this.run(async () => {
      await this.api.stopStrategy({
        strategy_id: strategy,
        reason,
        ...(where ? { portfolio_id: where } : {}),
      });
      this.reason.set('');
      this.tried.set(false);
      this.toasts.success(`Stopped ${this.strategyName(strategy)}.`);
    });
  }

  async resume(s: StrategyStopView): Promise<void> {
    if (this.busy()) return;
    const reason = await this.confirm.confirmWithReason({
      title: `Resume ${this.strategyName(s.strategy_id)}?`,
      message: `It opens orders again in ${this.portfolioName(s.portfolio_id)} from the next trading run.${
        s.real_money ? ' Real money: your authenticator code is asked for next.' : ''
      }`,
      confirmLabel: 'Resume',
    });
    if (reason === null) return;
    if (s.real_money && !(await this.stepUp.ensure('Resume a strategy'))) return;
    await this.run(async () => {
      await this.api.resumeStrategy(s.id, { reason });
      this.toasts.success(`Resumed ${this.strategyName(s.strategy_id)}.`);
    });
  }

  private async run(work: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    try {
      await work();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
      this.stops.reload();
    }
  }
}
