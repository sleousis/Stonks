import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';

import { BusyButton } from '../../shared/ui/busy-button';
import type { PlanView, PlanWholeFundView } from '../../api/models';
import { PlansService } from '../../api/plans.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate, formatNumber, formatPercent } from '../../core/format/format';
import { ApiError, errorMessage } from '../../core/http/api-error';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { fundProblem } from './plan-text';

/**
 * One broad fund as the whole of a fixed mix plan (REQ-PORT-RULE-5): what
 * Stonks sees inside it, the limit it would pass, and the person's one yes,
 * which they can take back. In the form it only says what is coming, because
 * the yes belongs to a saved plan.
 */
@Component({
  selector: 'app-plan-fund',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe],
  template: `
    @let f = fund();
    @if (f.problem) {
      <p>
        {{
          t('{ticker} cannot be the whole plan: {why}.', {
            ticker: f.ticker,
            why: problem(f.problem),
          })
        }}
        {{ capLine() }}
      </p>
    } @else if (f.confirmed_at) {
      <p>
        {{
          t('{ticker} may be the whole plan. You said yes on {date}.', {
            ticker: f.ticker,
            date: date(f.confirmed_at),
          })
        }}
        {{ inside() }}
      </p>
    } @else {
      <p>{{ inside() }} {{ capLine() }}</p>
      @if (!plan()) {
        <p>{{ 'Once the plan is saved, you can let the fund be all of it on its page.' | t }}</p>
      }
    }
    @if (plan(); as p) {
      @if (p.status !== 'ended') {
        @if (f.confirmed_at) {
          <button
            type="button"
            class="btn"
            [disabled]="disabled()"
            [appBusy]="busy()"
            (click)="say(false)"
          >
            {{ 'Take it back' | t }}
          </button>
        } @else if (!f.problem) {
          <button
            type="button"
            class="btn"
            [disabled]="disabled()"
            [appBusy]="busy()"
            (click)="say(true)"
          >
            {{ 'Let this fund be the whole plan' | t }}
          </button>
        }
      }
    }
  `,
  styles: `
    :host {
      display: grid;
      justify-items: start;
      gap: var(--space-2);
      min-width: 0;
      max-width: var(--measure);
      color: var(--ink-2);
    }
    p {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .btn {
      height: auto;
      white-space: normal;
    }
  `,
})
export class PlanFund {
  private readonly api = inject(PlansService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  readonly fund = input.required<PlanWholeFundView>();
  /** The saved plan. Null in the form, where nothing can be confirmed yet. */
  readonly plan = input<PlanView | null>(null);
  readonly disabled = input(false);
  readonly changed = output<PlanView>();

  protected readonly t = t;
  protected readonly problem = fundProblem;
  protected readonly busy = signal(false);
  protected readonly date = (d: string) => formatDate(d);

  /** "Stonks sees 1,600 names in SWDA.AS. The largest is 5.1% of it." */
  protected readonly inside = computed(() => {
    const f = this.fund();
    return t('Names Stonks sees in {ticker}: {n}. The largest part is {share} of it.', {
      n: formatNumber(f.names, { digits: 0 }),
      ticker: f.ticker,
      share: formatPercent(f.largest, { digits: 1 }),
    });
  });
  protected readonly capLine = computed(() =>
    t('Your limit for one ticker is {cap}, so the plan buys it only up to there.', {
      cap: formatPercent(this.fund().cap, { digits: 0 }),
    }),
  );

  protected async say(yes: boolean): Promise<void> {
    const p = this.plan();
    if (!p || this.busy()) return;
    const f = this.fund();
    if (yes) {
      const sure = await this.confirm.confirm({
        title: t('Let {ticker} be the whole plan?', { ticker: f.ticker }),
        message: t(
          'Only this plan may then go past your limit for one ticker, and only with this fund. Every other limit and every stop still holds. Stonks looks inside the fund again before each buy.',
        ),
        confirmLabel: t('Yes, let it'),
        ticket: {
          kind: t('Plan'),
          live: p.money === 'real',
          orders: false,
          lines: [
            { label: t('Fund'), value: f.ticker },
            { label: t('Names inside'), value: formatNumber(f.names, { digits: 0 }) },
            { label: t('Largest part'), value: formatPercent(f.largest, { digits: 1 }) },
            {
              label: t('Your limit for one ticker'),
              value: formatPercent(f.cap, { digits: 0 }),
            },
          ],
        },
      });
      if (!sure) return;
    }
    this.busy.set(true);
    try {
      this.changed.emit(await this.api.wholeFund(p.id, f.ticker, yes));
    } catch (e) {
      // The error interceptor already showed the API's own message.
      if (!(e instanceof ApiError)) this.toasts.error(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }
}
