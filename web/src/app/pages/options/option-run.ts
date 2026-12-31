import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { OptionRunOrderView, OptionRunView } from '../../api/models';
import { OptionsService } from '../../api/options.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { CheckList } from '../../shared/ui/check-list';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { PermissionNote } from '../../shared/ui/permission-note';
import { StatusPill } from '../../shared/ui/status-pill';
import { ticketStatusLook } from '../tickets/ticket-words';
import { dayText, evidenceItems, tapeCells, uncounted, worstLossText } from './option-runs-view';
import { optionsStrategyName, structureLabel } from './options-view';

/** Orders shown before the rest folds. */
const ORDERS_SHOWN = 5;

/**
 * One options strategy that runs each day (REQ-LEAD-OPT-1 to -3): what it
 * did on its last day, the worst loss of each order before entry, and on
 * paper the evidence it still needs before real money. The paper tape
 * prints one cell for each trading day that counted.
 */
@Component({
  selector: 'app-option-run',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CheckList, ModeStamp, PermissionNote, RouterLink, StatusPill, TranslatePipe],
  template: `
    @let r = run();
    <article class="run" [attr.aria-labelledby]="'run-' + r.id">
      <header>
        <div class="who">
          <h3 [id]="'run-' + r.id">
            {{ name() }}
            <app-mode-stamp size="sm" [live]="!r.paper" />
          </h3>
          <p class="meta">
            @for (u of r.underlyings; track u) {
              <span class="ticker">{{ u }}</span>
            }
            <a
              class="text-link"
              routerLink="/insights"
              [queryParams]="{ portfolio: r.portfolio_id }"
              >{{ r.portfolio_name }}</a
            >
            <span>{{ 'Started {day}' | t: { day: date(r.started_at) } }}</span>
          </p>
        </div>
        @if (r.status === 'running') {
          @if (canStop()) {
            <button type="button" class="btn btn-compact" [disabled]="stopping()" (click)="stop()">
              {{ stopping() ? ('Stopping' | t) : ('Stop' | t) }}
            </button>
          } @else {
            <app-permission-note permission="paper.manage" />
          }
        } @else {
          <app-status-pill status="stopped" tone="neutral" [label]="'Stopped' | t" />
        }
      </header>

      @if (r.status !== 'running' && r.stop_reason) {
        <p class="line">{{ 'Why it stopped: {reason}' | t: { reason: r.stop_reason } }}</p>
      }

      @if (r.paper && r.status === 'running' && cells().length) {
        <div class="tape" role="img" [attr.aria-label]="tapeLabel()">
          @for (on of cells(); track $index) {
            <span [class.on]="on" [class.last]="$index === printed() - 1"></span>
          }
        </div>
      }

      @if (lastDay(); as d) {
        <p class="line" data-testid="run-last-day">
          <span class="num">{{ date(d.as_of) }}</span>
          {{ lastText() }}
        </p>
        @if (d.dropped?.length) {
          <details class="more">
            <summary>
              <span class="disclosure-chev" aria-hidden="true"></span>
              {{ 'What it wanted and did not order' | t }}
            </summary>
            <ul class="why">
              @for (why of d.dropped; track why) {
                <li>{{ why }}</li>
              }
            </ul>
          </details>
        }
      } @else if (r.status === 'running') {
        <p class="line">{{ 'Its first day runs after the next US close.' | t }}</p>
      }
      @if (skipped(); as n) {
        <p class="line quiet">
          {{
            n === 1
              ? ('1 recent day did not count.' | t)
              : ('{n} recent days did not count.' | t: { n })
          }}
        </p>
      }

      @if (r.paper && r.status === 'running') {
        <section class="evidence" [attr.aria-labelledby]="'run-evidence-' + r.id">
          <h4 [id]="'run-evidence-' + r.id">
            {{ r.ready_for_real_money ? ('Ready for real money' | t) : ('Before real money' | t) }}
          </h4>
          <app-check-list [label]="'What it needs before real money' | t" [items]="checks()" />
          @if (r.ready_for_real_money) {
            <p class="line">
              {{ 'You can start it in your own portfolio, under Options strategy.' | t }}
              <a class="text-link" routerLink="/going-live">{{ 'Real-money settings' | t }}</a>
            </p>
          }
        </section>
      }

      @if (orders().length) {
        <div class="orders">
          <div class="orders-head" aria-hidden="true">
            <span>{{ 'Decided' | t }}</span>
            <span>{{ 'Order' | t }}</span>
            <span class="end">{{ 'It can lose up to' | t }}</span>
            <span></span>
          </div>
          <ul [attr.aria-label]="'Its orders' | t">
            @for (o of orders(); track o.combo_id) {
              <li>
                <span class="num day">{{ date(o.decided_on) }}</span>
                <span class="what">
                  {{ o.effect === 'open' ? ('Open' | t) : ('Close' | t) }}
                  <span class="ticker">{{ o.underlying }}</span>
                  {{ structure(o.structure) }}
                </span>
                <span class="most">
                  @if (loss(o); as text) {
                    <span class="visually-hidden">{{ 'It can lose up to' | t }} </span>{{ text }}
                  }
                </span>
                <span class="state">
                  @if (o.status) {
                    @let look = ticketLook(o.status);
                    <app-status-pill
                      [status]="o.status"
                      [label]="look.label"
                      [tone]="look.tone"
                      [form]="look.form"
                    />
                  }
                </span>
              </li>
            }
          </ul>
          @if (orderCount() > orders().length) {
            <button type="button" class="btn btn-link" (click)="all.set(true)">
              {{ 'Show all {n}' | t: { n: orderCount() } }}
            </button>
          }
        </div>
      }
    </article>
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
      min-width: 0;
    }
    .run {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
      padding: var(--space-4) 0;
      border-bottom: 1px solid var(--rule);
    }
    :host(:last-child) .run {
      border-bottom: 0;
    }
    header {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-start;
      justify-content: space-between;
      gap: var(--space-2) var(--space-4);
    }
    .who {
      display: grid;
      gap: var(--space-1);
      min-width: 0;
    }
    h3,
    h4,
    p {
      margin: 0;
    }
    h3 {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      font-size: var(--text-lg);
      font-weight: var(--weight-semibold);
    }
    h4 {
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .meta {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1) var(--space-3);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .line {
      max-width: 70ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .quiet {
      color: var(--muted);
    }
    /* The paper tape: one cell per trading day the strategy needs. A day
       that counted is printed in ink, the newest one in cobalt. */
    .tape {
      display: grid;
      grid-auto-flow: column;
      grid-auto-columns: minmax(0, 1fr);
      gap: 3px;
      max-width: 36rem;
      height: 20px;

      span {
        border: 1px solid var(--rule);
        background: var(--sunk);
      }
      .on {
        border-color: var(--ink);
        background: var(--ink);
      }
      .on.last {
        border-color: var(--accent);
        background: var(--accent);
      }
    }
    @media (forced-colors: active) {
      .tape .on {
        background: CanvasText;
        forced-color-adjust: none;
      }
    }
    .more summary {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      min-height: var(--touch-min);
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
      cursor: pointer;
    }
    .why {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding-left: var(--space-5);
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .evidence {
      max-width: 46rem;
    }
    .orders ul {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .orders-head,
    .orders li {
      display: grid;
      grid-template-columns: 7rem minmax(0, 1fr) minmax(0, 1fr) 9rem;
      gap: var(--space-1) var(--space-3);
      align-items: center;
    }
    .orders-head {
      padding-bottom: var(--space-1);
      border-bottom: 1px solid var(--rule);
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .orders li {
      min-height: var(--row-h, 40px);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      font-size: var(--text-sm);
    }
    .end,
    .most {
      text-align: right;
    }
    /* The most it can lose is a limit, not a loss, so it stays in ink. */
    .most {
      font-variant-numeric: tabular-nums;
      overflow-wrap: anywhere;
    }
    .state {
      justify-self: end;
    }
    @include bp.phone {
      .orders-head {
        display: none;
      }
      .orders li {
        grid-template-columns: minmax(0, 1fr) auto;
      }
      .what {
        grid-column: 1 / -1;
        grid-row: 1;
      }
      .day {
        grid-row: 2;
        color: var(--muted);
      }
      .state {
        grid-row: 2;
      }
      .most {
        grid-column: 1 / -1;
        text-align: left;
        color: var(--ink-2);

        &:empty {
          display: none;
        }
      }
    }
  `,
})
export class OptionRun {
  private readonly api = inject(OptionsService);
  private readonly confirm = inject(ConfirmService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  readonly run = input.required<OptionRunView>();
  /** The run after a stop. */
  readonly changed = output<OptionRunView>();

  protected readonly stopping = signal(false);
  protected readonly all = signal(false);
  protected readonly date = formatDate;
  protected readonly structure = structureLabel;
  protected readonly loss = worstLossText;
  protected readonly ticketLook = ticketStatusLook;

  protected readonly canStop = computed(() => this.session.can('paper.manage'));
  protected readonly name = computed(() => optionsStrategyName(this.run().strategy));
  protected readonly checks = computed(() => evidenceItems(this.run().evidence ?? []));
  protected readonly cells = computed(() => tapeCells(this.run().evidence ?? []));
  protected readonly printed = computed(() => this.cells().filter(Boolean).length);
  protected readonly tapeLabel = computed(() =>
    t('{have} of {need} trading days on paper counted', {
      have: this.printed(),
      need: this.cells().length,
    }),
  );
  protected readonly lastDay = computed(() => this.run().days?.[0] ?? null);
  protected readonly lastText = computed(() => {
    const d = this.lastDay();
    return d ? dayText(d, this.run().currency) : '';
  });
  protected readonly skipped = computed(() => uncounted((this.run().days ?? []).slice(1)));
  private readonly allOrders = computed<OptionRunOrderView[]>(() => this.run().orders ?? []);
  protected readonly orders = computed(() =>
    this.all() ? this.allOrders() : this.allOrders().slice(0, ORDERS_SHOWN),
  );
  protected readonly orderCount = computed(() => this.allOrders().length);

  protected async stop(): Promise<void> {
    const r = this.run();
    if (this.stopping() || !this.canStop()) return;
    const reason = await this.confirm.confirmWithReason({
      title: t('Stop {strategy} in {portfolio}?', {
        strategy: this.name(),
        portfolio: r.portfolio_name,
      }),
      message: t('It opens nothing new. Its open positions still close before their expiry.'),
      confirmLabel: t('Stop the strategy'),
      tone: r.paper ? 'default' : 'danger',
    });
    if (reason === null) return;
    this.stopping.set(true);
    try {
      this.changed.emit(await this.api.stopRun(r.id, { reason }));
      this.toasts.success(t('{strategy} has stopped.', { strategy: this.name() }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.stopping.set(false);
    }
  }
}
