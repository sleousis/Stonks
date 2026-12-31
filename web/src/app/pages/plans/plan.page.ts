import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { PlanStopView, PlanView } from '../../api/models';
import { type PlanAction, PlansService } from '../../api/plans.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate, formatMoney } from '../../core/format/format';
import { ApiError, errorMessage } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { PlanChange } from './plan-change';
import { PlanDates } from './plan-dates';
import { PlanDrafts } from './plan-drafts';
import { PlanFund } from './plan-fund';
import { PlanMix } from './plan-mix';
import { PlanMoney } from './plan-money';
import { PlanNext } from './plan-next';
import { PlanOwn } from './plan-own';
import { PlanReplay } from './plan-replay';
import {
  ACTS,
  amountLine,
  moneyLine,
  planTitle,
  reasonText,
  stampStage,
  targetLine,
} from './plan-text';

/**
 * One plan: when the next date is, what it will buy, what it costs, what is
 * carried over and whether the money is paper or real (REQ-LEAD-EASE-2).
 * Around it: changes that wait as drafts, a halt that stops it, the tickers
 * it stopped buying and why (REQ-LEAD-PLAN-11), the way to the person's
 * broker (REQ-LEAD-PLAN-3), the mix beside its target (REQ-LEAD-BUY-6), the
 * dates so far and a replay. Pause, resume, skip, change and end are a tap
 * or two each (REQ-LEAD-PLAN-7).
 */
@Component({
  selector: 'app-plan-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    GuardedSection,
    PageHeader,
    PermissionNote,
    ModeStamp,
    LoadingState,
    ErrorState,
    PlanChange,
    PlanDates,
    PlanDrafts,
    PlanFund,
    PlanMix,
    PlanMoney,
    PlanNext,
    PlanOwn,
    PlanReplay,
    RouterLink,
    TranslatePipe,
  ],
  template: `
    @if (plan.error(); as err) {
      <app-page-header
        [title]="'Plan' | t"
        [description]="'A set amount into one of your portfolios on a schedule.' | t"
        backPath="/plans"
        [backLabel]="'Your plans' | t"
      />
      <app-error-state
        [title]="'Could not load the plan' | t"
        [error]="err"
        (retry)="plan.reload()"
      />
    } @else if (!plan.hasValue()) {
      <app-page-header
        [title]="'Plan' | t"
        [description]="'A set amount into one of your portfolios on a schedule.' | t"
        backPath="/plans"
        [backLabel]="'Your plans' | t"
      />
      <app-loading-state [label]="'Loading the plan' | t" [rows]="4" />
    } @else {
      @let p = plan.value();
      <app-page-header
        [title]="title(p)"
        [description]="(p.terms.name ? amount(p) + '. ' : '') + target(p) + '.'"
        backPath="/plans"
        [backLabel]="'Your plans' | t"
      />

      @if (p.drafts?.length) {
        <section *appSection class="page-section" aria-labelledby="drafts-title">
          <header class="section-head">
            <h2 id="drafts-title">{{ 'A change waits for you' | t }}</h2>
          </header>
          <div class="section-body">
            <p class="lead">
              {{ 'It does nothing until you make it here.' | t }}
            </p>
            <app-plan-drafts [plan]="p" [disabled]="!canManage()" (changed)="show($event)" />
          </div>
        </section>
      }

      <section *appSection class="page-section next" aria-labelledby="next-title">
        <header class="section-head">
          <h2 id="next-title">{{ 'Next date' | t }}</h2>
          <app-mode-stamp [live]="p.money === 'real'" [stage]="stage(p)" />
        </header>
        <div class="section-body">
          <p class="lead">{{ money(p) }}</p>
          <p class="lead">
            <strong>{{ acts(p).label | t }}.</strong> {{ acts(p).help | t }}
          </p>
          @if (p.status !== 'active') {
            <p class="lead">
              {{
                p.status === 'paused'
                  ? ('This plan is paused. Nothing is bought until you resume it.' | t)
                  : ('This plan has ended.' | t)
              }}
            </p>
          }
          @if (p.halts?.length) {
            <div class="callout" data-tone="error" role="status">
              <p class="callout-title">{{ 'Trading is stopped, so this plan buys nothing' | t }}</p>
              @for (h of p.halts; track h) {
                <p>{{ h }}</p>
              }
              <p>
                {{ 'It goes on by itself once trading resumes.' | t }}
                <a class="text-link" routerLink="/ops/halts">{{ 'See the stop' | t }}</a>
              </p>
            </div>
          }
          @if (p.next; as n) {
            <app-plan-next class="next-view" [next]="n" [currency]="p.terms.currency" />
          }
        </div>
      </section>

      @if (p.own_plan; as own) {
        <section *appSection class="page-section" aria-labelledby="own-title">
          <header class="section-head">
            <h2 id="own-title">{{ "Your broker's own plan" | t }}</h2>
          </header>
          <div class="section-body">
            <app-plan-own [own]="own" [acts]="p.terms.acts ?? 'remind'" />
          </div>
        </section>
      }

      @if (p.whole_fund; as f) {
        <section *appSection class="page-section" aria-labelledby="fund-title">
          <header class="section-head">
            <h2 id="fund-title">{{ 'One fund as the whole plan' | t }}</h2>
          </header>
          <div class="section-body">
            <app-plan-fund
              [fund]="f"
              [plan]="p"
              [disabled]="!canManage()"
              (changed)="show($event)"
            />
          </div>
        </section>
      }

      @if (p.stops?.length) {
        <section *appSection class="page-section" aria-labelledby="stops-title">
          <header class="section-head">
            <h2 id="stops-title">{{ 'Not bought for now' | t }}</h2>
          </header>
          <div class="section-body">
            <p class="lead">
              {{
                'The plan keeps their share of the money and never picks something else for you. Change the mix when you know what you want.'
                  | t
              }}
            </p>
            <ul class="stops" role="list">
              @for (s of p.stops; track s.ticker) {
                <li>
                  <span class="ticker">{{ s.ticker }}</span>
                  <span class="why">{{ reasonText(s.reason) }}</span>
                  <span class="num-text muted">{{ kept(s, p) }}</span>
                </li>
              }
            </ul>
          </div>
        </section>
      }

      @if (p.terms.target.kind === 'mix' && p.drift) {
        <section *appSection class="page-section" aria-labelledby="mix-title">
          <header class="section-head">
            <h2 id="mix-title">{{ 'The mix' | t }}</h2>
          </header>
          <div class="section-body">
            <app-plan-mix [plan]="p" />
          </div>
        </section>
      }

      @if (p.status !== 'ended') {
        <section *appSection class="page-section" aria-labelledby="actions-title">
          <header class="section-head">
            <h2 id="actions-title">{{ 'Change the plan' | t }}</h2>
          </header>
          <div class="section-body">
            <div class="actions">
              @if (p.status === 'active') {
                <button
                  type="button"
                  class="btn"
                  [disabled]="!canManage()"
                  [appBusy]="busy()"
                  (click)="act(p, 'pause')"
                >
                  {{ 'Pause' | t }}
                </button>
                <button
                  type="button"
                  class="btn"
                  [disabled]="!canManage() || !p.next || p.next.skipped"
                  [appBusy]="busy()"
                  (click)="act(p, 'skip')"
                >
                  {{ 'Skip the next date' | t }}
                </button>
              } @else {
                <button
                  type="button"
                  class="btn btn-primary"
                  [disabled]="!canManage()"
                  [appBusy]="busy()"
                  (click)="act(p, 'resume')"
                >
                  {{ 'Resume' | t }}
                </button>
              }
              <button
                type="button"
                class="btn"
                [disabled]="!canManage()"
                [appBusy]="busy()"
                [attr.aria-expanded]="changing()"
                (click)="changing.set(!changing())"
              >
                {{ 'Change how it works' | t }}
              </button>
              <button
                type="button"
                class="btn btn-danger"
                [disabled]="!canManage()"
                [appBusy]="busy()"
                (click)="act(p, 'end')"
              >
                {{ 'End' | t }}
              </button>
              <app-permission-note permission="portfolio.manage" />
            </div>
            @if (changing()) {
              <app-plan-change
                [plan]="p"
                (changed)="show($event); changing.set(false)"
                (closed)="changing.set(false)"
              />
            }
            @if (p.broker && p.terms.book !== 'broker') {
              <div class="way">
                <h3>{{ 'On the way to buying at your broker' | t }}</h3>
                @if (p.broker.missing.length) {
                  <p>
                    {{
                      t(
                        'Paper days: {n} of {need}. A day counts while the plan holds its mix on paper.',
                        {
                          n: p.broker.paper_days,
                          need: p.broker.paper_days_needed,
                        }
                      )
                    }}
                  </p>
                  <ul>
                    @for (m of p.broker.missing; track m) {
                      <li>{{ m }}</li>
                    }
                  </ul>
                  <a
                    class="text-link"
                    routerLink="/going-live"
                    [queryParams]="{ portfolio: p.portfolio_id }"
                    >{{ 'See the whole path' | t }}</a
                  >
                } @else {
                  <p>
                    {{
                      'Every step is done. You can let the plan buy at your broker with Change how it works.'
                        | t
                    }}
                  </p>
                }
              </div>
            }
          </div>
        </section>
      }

      @if (p.totals?.deposited) {
        <section *appSection class="page-section" aria-labelledby="money-title">
          <header class="section-head">
            <h2 id="money-title">{{ 'The money so far' | t }}</h2>
          </header>
          <div class="section-body">
            <app-plan-money [plan]="p" />
          </div>
        </section>
      }

      <section *appSection class="page-section" aria-labelledby="dates-title">
        <header class="section-head">
          <h2 id="dates-title">{{ 'Dates so far' | t }}</h2>
        </header>
        <div class="section-body">
          <app-plan-dates [plan]="p" [dates]="dates" (changed)="reload()" />
        </div>
      </section>

      @if (p.terms.target.kind === 'mix') {
        <section *appSection class="page-section" aria-labelledby="replay-title">
          <header class="section-head">
            <h2 id="replay-title">{{ 'How it would have gone' | t }}</h2>
          </header>
          <div class="section-body">
            <app-plan-replay [plan]="p" />
          </div>
        </section>
      }
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-6);
      grid-template-columns: minmax(0, 1fr);
      min-width: 0;
    }
    .section-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-3);
    }
    .lead {
      margin: 0 0 var(--space-2);
      max-width: var(--measure);
      color: var(--ink-2);
    }
    .lead strong {
      color: var(--ink);
      font-weight: var(--weight-semibold);
    }
    .callout {
      margin-top: var(--space-3);
      overflow-wrap: anywhere;
    }
    .next-view {
      margin-top: var(--space-4);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .stops {
      display: grid;
      margin: var(--space-2) 0 0;
      padding: 0;
      list-style: none;
    }
    .stops li {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-1) var(--space-4);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    .stops .ticker {
      min-width: 7rem;
    }
    .stops .why {
      flex: 1 1 16rem;
      max-width: var(--measure);
    }
    .way {
      display: grid;
      gap: var(--space-2);
      max-width: var(--measure);
      margin-top: var(--space-6);
      color: var(--ink-2);
    }
    .way h3 {
      margin: 0;
      color: var(--ink);
      font-size: var(--text-md);
    }
    .way p,
    .way ul {
      margin: 0;
    }
    .way ul {
      display: grid;
      gap: var(--space-1);
      padding-left: var(--space-5);
    }
  `,
})
export class PlanPage {
  private readonly api = inject(PlansService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  /** The plan id, from the route. */
  readonly id = input.required<string>();

  protected readonly t = t;
  protected readonly reasonText = reasonText;

  readonly plan = resource({
    params: () => this.id(),
    loader: ({ params }) => this.api.get(params),
  });
  readonly dates = resource({
    params: () => this.id(),
    loader: ({ params }) => this.api.dates(params),
  });

  readonly busy = signal(false);
  readonly changing = signal(false);
  readonly canManage = computed(() => this.session.can('portfolio.manage'));

  title = (p: PlanView) => planTitle(p);
  amount = (p: PlanView) => amountLine(p.terms);
  target = (p: PlanView) => targetLine(p.terms);
  money = (p: PlanView) => moneyLine(p);
  stage = (p: PlanView) => stampStage(p);
  acts = (p: PlanView) => ACTS.find((a) => a.value === (p.terms.acts ?? 'remind'))!;

  /** "Since 3 Mar 2026. 40.00 kept so far." */
  kept(s: PlanStopView, p: PlanView): string {
    const since = s.since ? t('Since {date}.', { date: formatDate(s.since) }) : '';
    return s.kept
      ? `${since} ${t('{money} kept so far.', {
          money: formatMoney(s.kept, { currency: p.terms.currency }),
        })}`.trim()
      : since;
  }

  /** The plan after a change, with its dates read again. */
  show(p: PlanView): void {
    this.plan.set(p);
    this.dates.reload();
  }

  reload(): void {
    this.plan.reload();
    this.dates.reload();
  }

  private static readonly ASK: Record<
    PlanAction,
    { title: string; message: string; verb: string }
  > = {
    pause: {
      title: msg('Pause this plan?'),
      message: msg(
        'Nothing is bought while it is paused. Dates that pass are skipped, never bought later.',
      ),
      verb: msg('Pause'),
    },
    resume: {
      title: msg('Resume this plan?'),
      message: msg('It goes on from its next date.'),
      verb: msg('Resume'),
    },
    skip: {
      title: msg('Skip the next date?'),
      message: msg('Only the next date is skipped. The plan goes on after it.'),
      verb: msg('Skip it'),
    },
    end: {
      title: msg('End this plan?'),
      message: msg(
        'It stops for good. What it bought stays in the portfolio, and its dates stay here.',
      ),
      verb: msg('End the plan'),
    },
  };

  async act(p: PlanView, action: PlanAction): Promise<void> {
    const ask = PlanPage.ASK[action];
    const yes = await this.confirm.confirm({
      title: t(ask.title),
      message: t(ask.message),
      confirmLabel: t(ask.verb),
      tone: action === 'end' ? 'danger' : 'default',
    });
    if (!yes || this.busy()) return;
    this.busy.set(true);
    try {
      this.show(await this.api.act(p.id, action));
    } catch (e) {
      // The error interceptor already showed the API's own message.
      if (!(e instanceof ApiError)) this.toasts.error(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }
}
