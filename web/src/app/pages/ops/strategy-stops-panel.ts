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
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { FirstView } from '../../shared/first-view';
import { liveReads } from '../../shared/live-reads';
import { BusyButton } from '../../shared/ui/busy-button';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState } from '../../shared/ui/states';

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
 * strategy for everyone stays Retire, for its author and admins. Resuming one on real
 * money asks for a fresh code.
 */
@Component({
  selector: 'app-strategy-stops-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, ErrorState, ModeStamp, PermissionNote, TranslatePipe],
  template: `
    <section class="page-section" aria-labelledby="stops-title">
      <div class="section-head">
        <h2 id="stops-title">
          {{ 'Stopped strategies' | t }}
          @if (active().length) {
            <span class="count num">{{ active().length }}</span>
          }
        </h2>
      </div>
      <p class="intro">
        {{
          'Stop one strategy in your own portfolios. It opens nothing new there; its exits and the positions it holds go on. Stopping a strategy for everyone is Retire, for its author and admins.'
            | t
        }}
      </p>
      <!-- A read that failed never looks like "nothing is stopped". -->
      @if (stops.error(); as err) {
        <app-error-state
          [title]="'Could not load the stopped strategies' | t"
          [error]="err"
          (retry)="stops.reload()"
        />
      } @else if (active().length) {
        <ul class="stop-list" [attr.aria-label]="'Stopped strategies' | t">
          @for (s of active(); track s.id) {
            <li class="stop">
              <div class="stop-text">
                <p class="stop-title">
                  <strong>{{ strategyName(s.strategy_id) }}</strong>
                  <span class="muted">{{
                    'in {portfolio}' | t: { portfolio: portfolioName(s.portfolio_id) }
                  }}</span>
                  <app-mode-stamp [live]="!!s.real_money" />
                </p>
                <p class="muted stop-facts">{{ s.reason | t }} · {{ when(s.stopped_at) }}</p>
              </div>
              <button
                type="button"
                class="btn"
                [class.btn-live]="!!s.real_money"
                [appBusy]="busy()"
                (click)="resume(s)"
              >
                {{ 'Resume' | t }}
              </button>
            </li>
          }
        </ul>
      } @else {
        <!-- One line for both, so the answer takes the place of the wait. -->
        <p class="quiet-line">
          {{
            (stops.hasValue() ? 'No strategy is stopped.' : 'Loading the stopped strategies') | t
          }}
        </p>
      }
      @if (subs.error(); as err) {
        <app-error-state
          [title]="'Could not load the strategies you follow' | t"
          [error]="err"
          (retry)="subs.reload()"
        />
      } @else if (strategies().length) {
        <form class="stop-form" novalidate (submit)="$event.preventDefault(); stop()">
          <div class="field">
            <label for="stop-strategy">{{ 'Strategy' | t }}</label>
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
            <label for="stop-where">{{ 'Where' | t }}</label>
            <select
              id="stop-where"
              class="input"
              [value]="where()"
              (change)="where.set($any($event.target).value)"
            >
              <option [value]="every">{{ 'Every portfolio of mine that follows it' | t }}</option>
              @for (p of pickedPortfolios(); track p) {
                <option [value]="p" [selected]="p === where()">{{ portfolioName(p) }}</option>
              }
            </select>
          </div>
          <div class="field">
            <label for="stop-reason">{{ 'Reason' | t }}</label>
            <input
              id="stop-reason"
              class="input"
              maxlength="500"
              [attr.aria-invalid]="tried() && !reason().trim()"
              [attr.aria-describedby]="tried() && !reason().trim() ? 'stop-reason-error' : null"
              [value]="reason()"
              (input)="reason.set($any($event.target).value)"
            />
            @if (tried() && !reason().trim()) {
              <span class="error" id="stop-reason-error">{{ 'Write the reason' | t }}</span>
            }
          </div>
          <div class="stop-actions">
            <button
              type="submit"
              class="btn btn-danger"
              [disabled]="!session.can('killswitch.user')"
              [appBusy]="busy()"
            >
              {{ 'Stop this strategy' | t }}
            </button>
            <app-permission-note permission="killswitch.user" />
          </div>
        </form>
      } @else if (subs.hasValue() && stops.hasValue() && !active().length) {
        <p class="quiet-line">{{ 'You follow no strategy that places orders.' | t }}</p>
      }
    </section>
  `,
  styles: `
    .intro {
      margin-top: var(--space-3);
      max-width: var(--measure);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .quiet-line {
      margin: var(--space-3) 0 0;
      color: var(--muted);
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
  protected readonly subs = resource({ loader: () => this.follows.list() });
  protected readonly active = computed(() => (this.stops.hasValue() ? this.stops.value() : []));
  protected readonly strategies = computed(() =>
    stoppableStrategies(this.subs.hasValue() ? this.subs.value() : []),
  );
  /** The strategy to stop. Your choice stays when the list is read again. */
  protected readonly picked = linkedSignal<ReturnType<typeof stoppableStrategies>, string>({
    source: this.strategies,
    computation: (list, prev) =>
      list.some((s) => s.id === prev?.value) ? prev!.value : (list[0]?.id ?? ''),
  });
  protected readonly pickedPortfolios = computed(
    () => this.strategies().find((s) => s.id === this.picked())?.portfolios ?? [],
  );
  /** Where to stop it, for the picked strategy while it still trades there. */
  protected readonly where = linkedSignal<{ strategy: string; in: readonly string[] }, string>({
    source: () => ({ strategy: this.picked(), in: this.pickedPortfolios() }),
    computation: (now, prev) =>
      prev?.source.strategy === now.strategy && now.in.includes(prev.value)
        ? prev.value
        : EVERY_PORTFOLIO,
  });
  protected readonly reason = signal('');
  protected readonly tried = signal(false);
  protected readonly busy = signal(false);

  constructor() {
    // It stands on the first screen: hold that until this has answered (REQ-UX-PAGE-8).
    inject(FirstView, { optional: true })?.wait(this.stops, this.subs);
    // A stop made elsewhere, or a follow that changed, shows within seconds (REQ-QUAL-LIFT-5).
    liveReads('halts', () => [this.stops]);
    liveReads('follows', () => [this.subs]);
  }

  protected strategyName(id: string): string {
    return this.strategies().find((s) => s.id === id)?.name ?? id;
  }

  protected portfolioName(id: string): string {
    return this.portfolios.options().find((p) => p.id === id)?.name ?? t('a portfolio of yours');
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
      title: t('Stop {name}?', { name: this.strategyName(strategy) }),
      message: t('It opens nothing new in {where}. Its exits and the positions it holds go on.', {
        where: where ? this.portfolioName(where) : t('every portfolio of yours that follows it'),
      }),
      confirmLabel: t('Stop this strategy'),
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
      this.toasts.success(t('Stopped {name}.', { name: this.strategyName(strategy) }));
    });
  }

  async resume(s: StrategyStopView): Promise<void> {
    if (this.busy()) return;
    const reason = await this.confirm.confirmWithReason({
      title: t('Resume {name}?', { name: this.strategyName(s.strategy_id) }),
      message:
        t('It opens orders again in {portfolio} from the next trading run.', {
          portfolio: this.portfolioName(s.portfolio_id),
        }) +
        (s.real_money ? ` ${t('Real money: your authenticator code is asked for next.')}` : ''),
      confirmLabel: t('Resume'),
    });
    if (reason === null) return;
    if (s.real_money && !(await this.stepUp.ensure(t('Resume a strategy')))) return;
    await this.run(async () => {
      await this.api.resumeStrategy(s.id, { reason });
      this.toasts.success(t('Resumed {name}.', { name: this.strategyName(s.strategy_id) }));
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
