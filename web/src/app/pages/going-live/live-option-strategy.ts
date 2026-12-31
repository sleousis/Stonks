import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
  viewChildren,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { LiveService } from '../../api/live.service';
import type { OptionDocumentView, OptionRunView } from '../../api/models';
import { OptionsService } from '../../api/options.service';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { OptionRun } from '../options/option-run';
import { optionsStrategyName } from '../options/options-view';
import { settleTickerFields } from '../ticker-settle';

const NOTE_MAX = 500;

/**
 * An options strategy with real money in one portfolio (REQ-LEAD-OPT-2,
 * -4, -5). Only a strategy that passed its backtest on real quotes and ran
 * on paper for 20 trading days and one full expiry can start, only the
 * portfolio's own trader starts it, and each order still waits for them.
 * Below it, what the trader found out about key information documents, which
 * an EU or UK retail account needs before it buys an option.
 */
@Component({
  selector: 'app-live-option-strategy',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    ErrorState,
    LoadingState,
    OptionRun,
    PermissionNote,
    RouterLink,
    StatusPill,
    TickerInput,
    TranslatePipe,
  ],
  templateUrl: './live-option-strategy.html',
  styleUrl: './live-option-strategy.scss',
})
export class LiveOptionStrategy {
  private readonly options = inject(OptionsService);
  private readonly live = inject(LiveService);
  private readonly confirm = inject(ConfirmService);
  private readonly stepUp = inject(StepUpService);
  private readonly toasts = inject(ToastService);
  private readonly session = inject(SessionService);

  readonly portfolioId = input.required<string>();
  readonly portfolioName = input.required<string>();

  protected readonly canManage = computed(() => this.session.can('live.manage'));
  protected readonly noteMax = NOTE_MAX;
  protected readonly date = formatDate;

  protected readonly runs = resource({ loader: () => this.options.runs() });
  protected readonly documents = resource({
    params: () => ({ id: this.portfolioId() }),
    loader: ({ params }) => this.live.optionDocuments(params.id),
  });

  private readonly all = computed(() => (this.runs.hasValue() ? this.runs.value() : []));
  protected readonly current = computed(
    () =>
      this.all().find((r) => r.portfolio_id === this.portfolioId() && r.status === 'running') ??
      null,
  );
  /** Paper runs with all their evidence, one for each strategy and settings. */
  protected readonly ready = computed(() => this.all().filter((r) => r.ready_for_real_money));
  protected readonly onPaper = computed(
    () => this.all().filter((r) => r.paper && r.status === 'running').length,
  );
  protected readonly picked = linkedSignal(() => this.ready()[0]?.id ?? '');
  protected readonly starting = signal(false);

  protected runName(r: OptionRunView): string {
    return t('{strategy} on {underlyings}', {
      strategy: optionsStrategyName(r.strategy),
      underlyings: r.underlyings.join(', '),
    });
  }

  protected replace(run: OptionRunView): void {
    this.runs.update((all) => all?.map((r) => (r.id === run.id ? run : r)));
  }

  protected async start(): Promise<void> {
    const tested = this.ready().find((r) => r.id === this.picked());
    if (!tested || this.starting() || !this.canManage()) return;
    const reason = await this.confirm.confirmWithReason({
      title: t('Run {strategy} with real money in {name}?', {
        strategy: this.runName(tested),
        name: this.portfolioName(),
      }),
      message: t(
        'It opens positions with real money after each US close. Each order waits for your approval and shows the most it can lose.',
      ),
      confirmLabel: t('Start with real money'),
      tone: 'danger',
      ticket: {
        kind: t('Options strategy'),
        live: true,
        lines: [
          { label: t('Portfolio'), value: this.portfolioName() },
          { label: t('Strategy'), value: optionsStrategyName(tested.strategy) },
          { label: t('Underlyings'), value: tested.underlyings.join(', ') },
        ],
      },
    });
    if (reason === null) return;
    if (!(await this.stepUp.ensure(t('Start an options strategy with real money')))) return;
    this.starting.set(true);
    try {
      const made = await this.live.startOptionRun(this.portfolioId(), {
        paper_run_id: tested.id,
        reason,
      });
      this.runs.update((all) => [made, ...(all ?? [])]);
      this.toasts.success(
        t('{strategy} runs in {name} from the next US close.', {
          strategy: optionsStrategyName(made.strategy),
          name: this.portfolioName(),
        }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.starting.set(false);
    }
  }

  // ---- key information documents ---------------------------------------------------

  protected readonly ticker = signal<string[]>([]);
  protected readonly found = signal(true);
  protected readonly note = signal('');
  protected readonly tried = signal(false);
  protected readonly saving = signal(false);
  private readonly tickerFields = viewChildren(TickerInput);

  protected readonly tickerError = computed(() =>
    this.tried() && !this.ticker().length ? t('Name the underlying, such as AAPL.US.') : null,
  );
  protected readonly noteError = computed(() =>
    this.tried() && !this.note().trim()
      ? this.found()
        ? t('Say where you found it.')
        : t('Say where you looked.')
      : null,
  );

  protected documentLabel(d: OptionDocumentView): string {
    if (d.status === 'known') return t('Found');
    if (d.status === 'refused') return t('Refused by the broker');
    if (d.status === 'unknown') return t('Not looked up yet');
    return t('None');
  }

  protected async record(): Promise<void> {
    if (this.saving() || !this.canManage()) return;
    await settleTickerFields(this.tickerFields());
    this.tried.set(true);
    const [underlying] = this.ticker();
    if (!underlying || !this.note().trim()) return;
    if (!(await this.stepUp.ensure(t('Record a key information document')))) return;
    this.saving.set(true);
    try {
      this.documents.set(
        await this.live.recordOptionDocument(this.portfolioId(), {
          underlying,
          known: this.found(),
          note: this.note().trim(),
        }),
      );
      this.ticker.set([]);
      this.note.set('');
      this.tried.set(false);
      this.toasts.success(t('Saved what you found for {ticker}.', { ticker: underlying }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.saving.set(false);
    }
  }
}
