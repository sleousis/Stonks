import {
  ChangeDetectionStrategy,
  Component,
  type ResourceRef,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { PlanBuyLineView, PlanDateView, PlanLineMark, PlanView } from '../../api/models';
import { type MoneyChoice, PlansService } from '../../api/plans.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate, formatMoney, formatPrice, formatQuantity } from '../../core/format/format';
import { ApiError, errorMessage } from '../../core/http/api-error';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { STATE_WORDS, reasonText, sharesText } from './plan-text';

/** A line being marked: which mark, and what the person typed. */
interface Marking {
  date: string;
  ticker: string;
  mark: 'done' | 'changed';
  shares: string;
  price: string;
  fee: string;
}

/** The question of a 409 `plan_split_question`, with the list's own numbers. */
interface SplitQuestion {
  ticker: string;
  /** New shares per old share. */
  factor: number;
  /** The list in today's shares. */
  new_shares: number;
}

/**
 * Every date a plan worked, newest first, each with its list. A reminder's
 * lines are marked done, changed or skipped (REQ-LEAD-MSG-1, -2), a paper
 * list that asked first takes a yes or a no (REQ-LEAD-PLAN-3), a missed date
 * can be bought after all, or asks what to do when its money never came
 * (REQ-LEAD-CASH-4), and numbers that look like shares from before a
 * split are asked about before they are stored (REQ-LEAD-PLAN-12).
 */
@Component({
  selector: 'app-plan-dates',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    ErrorState,
    LoadingState,
    ModeStamp,
    PermissionNote,
    RouterLink,
    TranslatePipe,
  ],
  templateUrl: './plan-dates.html',
  styleUrl: './plan-dates.scss',
})
export class PlanDates {
  private readonly api = inject(PlansService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  readonly plan = input.required<PlanView>();
  /** The dates, read by the page beside the plan. */
  readonly dates = input.required<ResourceRef<PlanDateView[] | undefined>>();
  /** Something changed: read the plan and its dates again. */
  readonly changed = output<void>();

  protected readonly t = t;
  protected readonly reasonText = reasonText;
  protected readonly busy = signal(false);
  protected readonly marking = signal<Marking | null>(null);
  protected readonly markError = signal<string | null>(null);
  protected readonly split = signal<SplitQuestion | null>(null);
  protected readonly canManage = computed(() => this.session.can('portfolio.manage'));

  protected readonly date = (d: string) => formatDate(d);
  protected readonly cash = (v: number) => formatMoney(v, { currency: this.plan().terms.currency });
  protected readonly price = (v: number | null | undefined) =>
    formatPrice(v, this.plan().terms.currency);
  protected readonly late = (n: number) =>
    n === 1 ? t('1 trading day late') : t('{n} trading days late', { n });

  /** A paper list that asked first and has no answer yet. */
  protected readonly asks = (d: PlanDateView) =>
    d.answer === 'waiting' && this.plan().status !== 'ended';
  protected readonly stateWord = (d: PlanDateView) =>
    this.asks(d) ? t('Waits for your yes') : t(STATE_WORDS[d.state]);

  /** The money never reached the broker, and nobody said what to do yet. */
  protected readonly asksMoney = (d: PlanDateView) =>
    d.state === 'missed' && d.money_choice === 'asked' && this.plan().status !== 'ended';

  protected lineText(line: PlanBuyLineView): string {
    if (line.entered_by_you) {
      return t('{n} at {price}', {
        n: formatQuantity(line.entered_shares ?? 0),
        price: this.price(line.entered_price),
      });
    }
    if (line.status === 'ordered' && line.filled_shares) {
      return t('{n} bought at {price}', {
        n: formatQuantity(line.filled_shares),
        price: this.price(line.fill_price),
      });
    }
    if (line.status === 'refused') return line.note ?? t('Refused');
    if (line.status === 'skipped') return line.reason ? reasonText(line.reason) : t('Skipped');
    return t('about {shares} at {price}', {
      shares: sharesText(line.shares),
      price: this.price(line.price),
    });
  }

  /** "Counted again after a 4 for 1 split. The list said 2 shares at 400." */
  protected splitText(line: PlanBuyLineView): string {
    const factor = line.split_factor ?? 1;
    const what =
      factor > 1
        ? t('Counted again after a {n} for 1 split.', { n: formatQuantity(factor) })
        : t('Counted again after a 1 for {n} split.', { n: formatQuantity(1 / factor) });
    return line.listed_shares == null
      ? what
      : what +
          ' ' +
          t('The list said {shares} at {price}.', {
            shares: sharesText(line.listed_shares),
            price: this.price(line.listed_price),
          });
  }

  /** What each answer to the question about a split would store. */
  protected stored(q: SplitQuestion, counted: 'old' | 'new'): string {
    const m = this.marking();
    const factor = counted === 'old' ? q.factor : 1;
    const shares = m?.mark === 'changed' ? Number(m.shares) * factor : q.new_shares;
    return t('store {n} at {price}', {
      n: formatQuantity(shares),
      price: this.price(Number(m?.price) / factor),
    });
  }

  async answer(d: PlanDateView, yes: boolean): Promise<void> {
    if (yes) {
      const lines = (d.lines ?? []).filter((l) => l.shares > 0 && l.status === 'open');
      const sure = await this.confirm.confirm({
        title: t('Buy this list?'),
        message: t('Stonks buys it on paper now, with the last prices.'),
        confirmLabel: t('Yes, buy it'),
        ticket: {
          kind: t('Plan'),
          live: false,
          orders: true,
          lines: lines.map((l) => ({ label: l.ticker, value: this.lineText(l) })),
        },
      });
      if (!sure) return;
    }
    await this.run(async () => {
      const now = await this.api.answer(this.plan().id, d.due_date, yes);
      this.toasts.success(this.answered(now, yes));
      this.changed.emit();
    });
  }

  /** What an answer did: a yes can wait for a run, or buy nothing at all. */
  private answered(now: PlanDateView, yes: boolean): string {
    if (!yes) return t('Not bought. The plan goes on.');
    if (now.state === 'working') {
      return t('Your yes is kept. The list is bought at the next run.');
    }
    return now.state === 'bought'
      ? t('Bought on paper.')
      : t('Nothing could be bought. The money goes to the next date.');
  }

  /** Skip, buy with what is there, or wait (REQ-LEAD-CASH-4). Buying asks first. */
  async chooseMoney(d: PlanDateView, choice: MoneyChoice): Promise<void> {
    if (choice === 'invest_what_arrived') {
      const yes = await this.confirm.confirm({
        title: t('Invest what arrived?'),
        message: t(
          "It is worked once with the money that is at your broker now and today's prices, never more than the plan's amount plus what it carried over.",
        ),
        confirmLabel: t('Invest what arrived'),
      });
      if (!yes) return;
    }
    await this.run(async () => {
      await this.api.chooseMoney(this.plan().id, d.due_date, choice);
      this.changed.emit();
    });
  }

  async catchUp(d: PlanDateView): Promise<void> {
    const yes = await this.confirm.confirm({
      title: t('Buy the date of {date}?', { date: formatDate(d.due_date) }),
      message: t("It is worked once, with today's prices, and adds to what the plan holds."),
      confirmLabel: t('Buy this date'),
    });
    if (!yes) return;
    await this.run(async () => {
      await this.api.catchUp(this.plan().id, d.due_date);
      this.changed.emit();
    });
  }

  protected startMark(d: PlanDateView, line: PlanBuyLineView, mark: 'done' | 'changed'): void {
    this.markError.set(null);
    this.split.set(null);
    this.marking.set({
      date: d.due_date,
      ticker: line.ticker,
      mark,
      shares: String(line.shares),
      price: line.price != null ? String(line.price) : '',
      fee: '',
    });
  }

  protected patchMark(key: 'shares' | 'price' | 'fee', value: string): void {
    this.split.set(null);
    this.marking.update((m) => (m ? { ...m, [key]: value } : m));
  }

  /** Store the mark. `counted` answers the question about a split. */
  async saveMark(counted: 'old' | 'new' | null = null): Promise<void> {
    const m = this.marking();
    if (!m) return;
    const price = Number(m.price);
    const shares = Number(m.shares);
    if (!(price > 0)) {
      this.markError.set(t('Type the price you paid.'));
      return;
    }
    if (m.mark === 'changed' && !(shares > 0)) {
      this.markError.set(t('Type how many shares you bought.'));
      return;
    }
    const body: PlanLineMark = {
      mark: m.mark,
      price,
      shares: m.mark === 'changed' ? shares : null,
      fee: m.fee ? Number(m.fee) : null,
      currency: this.plan().terms.currency,
      ...(counted ? { counted } : {}),
    };
    this.markError.set(null);
    await this.run(
      async () => {
        await this.api.mark(this.plan().id, m.date, m.ticker, body);
        this.marking.set(null);
        this.split.set(null);
        this.changed.emit();
      },
      (err) => {
        if (err instanceof ApiError && err.code === 'plan_split_question') {
          this.split.set(err.problem['split'] as SplitQuestion);
        } else {
          this.markError.set(errorMessage(err));
        }
      },
    );
  }

  async skipLine(d: PlanDateView, line: PlanBuyLineView): Promise<void> {
    await this.run(
      async () => {
        await this.api.mark(this.plan().id, d.due_date, line.ticker, { mark: 'skipped' });
        this.changed.emit();
      },
      (err) => this.toasts.error(errorMessage(err)),
    );
  }

  /** One write at a time. An API refusal without a handler was toasted already. */
  private async run(work: () => Promise<void>, failed?: (err: unknown) => void): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      await work();
    } catch (err) {
      if (failed) failed(err);
      else if (!(err instanceof ApiError)) this.toasts.error(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }
}
