import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import {
  type RetirementChoice,
  type RetirementChoiceView,
  RetirementChoicesService,
} from '../../api/retirement-choices.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { FirstView } from '../../shared/first-view';
import { BusyButton } from '../../shared/ui/busy-button';
import { PermissionNote } from '../../shared/ui/permission-note';

/** "AAPL.US", "AAPL.US and MSFT.US", "AAPL.US, MSFT.US and 2 more". */
export function heldWords(tickers: readonly string[]): string {
  if (tickers.length <= 1) return tickers[0] ?? t('its positions');
  if (tickers.length === 2) return t('{a} and {b}', { a: tickers[0], b: tickers[1] });
  if (tickers.length === 3) {
    return t('{a}, {b} and {c}', { a: tickers[0], b: tickers[1], c: tickers[2] });
  }
  return t('{a}, {b} and {n} more', { a: tickers[0], b: tickers[1], n: tickers.length - 2 });
}

/**
 * A strategy you follow stopped (REQ-STRAT-XA-2): its positions in your
 * portfolio are held until you choose. Sell them at the next run, or keep
 * them (the strategy trades them no more; you sell by hand when you like).
 * Shown on Today only while a question is open.
 */
@Component({
  selector: 'app-retired-holdings-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, PermissionNote, TranslatePipe],
  template: `
    @if (open().length) {
      <section class="retired band" aria-labelledby="home-retired">
        <h2 id="home-retired">{{ 'A strategy you follow stopped' | t }}</h2>
        <p class="line">
          {{ 'Its positions are held until you choose. Nothing is sold before that.' | t }}
        </p>
        <ul class="list">
          @for (c of open(); track c.id) {
            <li class="row">
              <p class="what">
                <strong>{{ c.strategy_name }}</strong> {{ 'holds' | t }} {{ held(c.tickers) }}
                {{ 'in' | t }} <strong>{{ c.portfolio_name }}</strong>.
              </p>
              @if (canAnswer()) {
                <div class="actions">
                  <button
                    type="button"
                    class="btn btn-primary"
                    [appBusy]="busy() === c.id"
                    (click)="answer(c, 'exit')"
                  >
                    {{ 'Sell at the next run' | t
                    }}<span class="visually-hidden">: {{ c.strategy_name }}</span>
                  </button>
                  <button
                    type="button"
                    class="btn"
                    [appBusy]="busy() === c.id"
                    (click)="answer(c, 'keep')"
                  >
                    {{ 'Keep them' | t
                    }}<span class="visually-hidden">: {{ c.strategy_name }}</span>
                  </button>
                </div>
              } @else {
                <app-permission-note permission="portfolio.trade" [action]="answerAction" />
              }
            </li>
          }
        </ul>
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .retired {
      display: grid;
      gap: var(--space-3);
    }
    h2 {
      font-size: var(--text-section);
      font-weight: var(--weight-bold);
    }
    .line {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .list {
      display: grid;
      gap: var(--space-4);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .row {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
    }
    .what {
      overflow-wrap: anywhere;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .actions .btn {
      min-height: 44px;
    }
  `,
})
export class RetiredHoldingsCard {
  private readonly api = inject(RetirementChoicesService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly session = inject(SessionService);

  /** Signed-in people only: an anonymous reader has no portfolio to ask about. */
  private readonly choices = resource({
    params: () => (this.session.signedIn() ? true : undefined),
    loader: () => this.api.list(),
  });

  constructor() {
    // It stands on the first screen: hold that until this has answered (REQ-UX-PAGE-8).
    inject(FirstView, { optional: true })?.wait(this.choices);
  }
  protected readonly busy = signal<string | null>(null);

  protected readonly open = computed<RetirementChoiceView[]>(() =>
    this.choices.hasValue() ? this.choices.value() : [],
  );
  protected readonly answerAction = msg('Sell or keep them');
  protected readonly canAnswer = computed(() => this.session.can('portfolio.trade'));
  protected readonly held = heldWords;

  protected async answer(c: RetirementChoiceView, choice: RetirementChoice): Promise<void> {
    const what = heldWords(c.tickers);
    const ok = await this.confirm.confirm({
      title: choice === 'exit' ? t('Sell {what}?', { what }) : t('Keep {what}?', { what }),
      message:
        choice === 'exit'
          ? t('The next trading run sells what {strategy} holds in {portfolio}.', {
              strategy: c.strategy_name,
              portfolio: c.portfolio_name,
            })
          : t(
              '{strategy} trades them no more. They stay in {portfolio} until you sell them yourself.',
              { strategy: c.strategy_name, portfolio: c.portfolio_name },
            ),
      confirmLabel: choice === 'exit' ? t('Sell at the next run') : t('Keep them'),
    });
    if (!ok) return;
    this.busy.set(c.id);
    try {
      await this.api.answer(c.id, choice);
      this.toasts.success(
        choice === 'exit'
          ? t('{what} will be sold at the next run.', { what })
          : t('You keep {what}.', { what }),
      );
      this.choices.reload();
    } finally {
      this.busy.set(null);
    }
  }
}
