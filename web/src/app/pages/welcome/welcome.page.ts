import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
  untracked,
  viewChildren,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import type {
  OnboardingStepView,
  OnboardingView,
  StepUpdate,
  StrategySummary,
} from '../../api/models';
import { MarketService } from '../../api/market.service';
import { type OnboardingStepId, OnboardingService } from '../../api/onboarding.service';
import { PortfoliosService } from '../../api/portfolios.service';
import { StrategiesService } from '../../api/strategies.service';
import { SubscriptionsService } from '../../api/subscriptions.service';
import { WatchlistsService } from '../../api/watchlists.service';
import { SessionService } from '../../core/auth/session.service';
import { FormFocusService } from '../../core/forms/form-focus.service';
import { ApiError } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { WatchlistContextService } from '../../core/watchlists/watchlist-context.service';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { NotificationSettings } from '../../shared/ui/notification-settings';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { settleTickerFields } from '../ticker-settle';
import { EmptyDataHints } from '../data/empty-data';
import {
  SYSTEM_COPY,
  canTurnOnAlerts,
  currentStep,
  orderedSteps,
  progressText,
  setupComplete,
  stepCopy,
} from './welcome-steps';
import { STATUS_WORDS } from '../../shared/governance-labels';
import { strategyDisplayName } from '../../shared/strategy-names';
import { TelegramLink } from '../notifications/telegram-link';
import { StatusPill } from '../../shared/ui/status-pill';
import { COPY } from '../signup/signup-copy';
import { PermissionNote } from '../../shared/ui/permission-note';

/** The starting cash of a paper portfolio the guide opens. */
const DEFAULT_PAPER_CASH = 100000;
/** Strategies the follow step lists before Show all. */
const SHORT_LIST = 6;

/**
 * The first-run guide: up to five plain steps, each can be skipped, progress
 * kept on the server for this person. The server leaves out a step the role
 * cannot do (REQ-ACCT-ID-14). The no-broker path comes first (follow a
 * strategy, turn on alerts), and the portfolio and watchlist steps are
 * optional (FR-01). Admins also see whether the install is
 * ready. Steps the data already shows done (a portfolio, a watchlist, a
 * strategy you follow, a device with alerts) tick themselves.
 */
@Component({
  selector: 'app-welcome-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    PermissionNote,
    RouterLink,
    PageHeader,
    ModeStamp,
    NotificationSettings,
    TelegramLink,
    LoadingState,
    ErrorState,
    EmptyState,
    StatusPill,
    TickerInput,
    TranslatePipe,
  ],
  templateUrl: './welcome.page.html',
  styleUrl: './welcome.page.scss',
})
export class WelcomePage {
  /** Names, never ids (F18): a starter's title, else `Stocks on the move 3fa9`. */
  protected strategyName(st: StrategySummary): string {
    return strategyDisplayName(st.id, { starter: st.starter });
  }
  protected statusWord(status: StrategySummary['status']): string {
    return t(STATUS_WORDS[status] ?? status);
  }
  private readonly api = inject(OnboardingService);
  private readonly portfoliosApi = inject(PortfoliosService);
  private readonly watchlistsApi = inject(WatchlistsService);
  private readonly strategiesApi = inject(StrategiesService);
  private readonly subscriptionsApi = inject(SubscriptionsService);
  private readonly market = inject(MarketService);
  private readonly toasts = inject(ToastService);
  private readonly formFocus = inject(FormFocusService);
  private readonly router = inject(Router);
  protected readonly session = inject(SessionService);
  protected readonly portfolios = inject(PortfolioContextService);
  private readonly watchlists = inject(WatchlistContextService);

  /** `?step=portfolio` opens that step first (links from empty money pages). */
  readonly step = input<string>();

  protected copyOf(id: OnboardingStepId) {
    return stepCopy(id, this.guide.hasValue() ? this.guide.value() : {});
  }
  protected readonly canTurnOnAlerts = canTurnOnAlerts;
  /** Only a channel this server can send on is offered (REQ-NOTIF-PREF-16). */
  protected offers(view: OnboardingView, channel: string): boolean {
    return view.alert_channels?.includes(channel) ?? true;
  }
  protected readonly systemCopy = SYSTEM_COPY;

  protected readonly guide = resource({ loader: () => this.api.get() });
  protected readonly system = resource({
    params: () => (this.session.isAdmin() ? { admin: true } : undefined),
    loader: () => this.api.system(),
  });
  /** A fresh install has no prices yet: say so, with who loads them (REQ-DATA-SURF-11). */
  private readonly prices = resource({ loader: () => this.market.coverage({ limit: 1 }) });
  protected readonly noPrices = computed(
    () => this.prices.hasValue() && this.prices.value().total === 0,
  );
  protected readonly hints = inject(EmptyDataHints);
  protected readonly strategies = resource({
    loader: async (): Promise<StrategySummary[]> => {
      const [active, shadow] = await Promise.all([
        this.strategiesApi.list({ status: 'active', limit: 100 }),
        this.strategiesApi.list({ status: 'shadow', limit: 100 }),
      ]);
      return [...active.items, ...shadow.items];
    },
  });

  /** The step shown open: the one the trader picked, else the first to do. */
  protected readonly open = linkedSignal<OnboardingView | undefined, OnboardingStepId | null>({
    source: () => (this.guide.hasValue() ? this.guide.value() : undefined),
    computation: (view, previous) => {
      if (!view) return null;
      const asked = untracked(this.step);
      if (!previous?.source && asked && view.steps.some((s) => s.id === asked)) {
        return asked as OnboardingStepId;
      }
      const prev = previous?.value;
      const stillTodo = prev && view.steps.find((s) => s.id === prev)?.state === 'todo';
      return stillTodo ? prev : currentStep(view);
    },
  });
  /** The steps in the guide's order: follow and alerts before the optional ones. */
  protected readonly steps = computed(() =>
    this.guide.hasValue() ? orderedSteps(this.guide.value().steps) : [],
  );
  /** Done once every step that matters is handled; the optional ones may wait. */
  protected readonly complete = computed(
    () => this.guide.hasValue() && setupComplete(this.guide.value().steps),
  );
  protected readonly progress = computed(() =>
    this.guide.hasValue() ? progressText(this.guide.value().steps) : '',
  );
  /** "1 of 3 done. Next: follow a strategy." from the guide, else what the page is for. */
  protected readonly standfirst = computed(() => {
    if (!this.guide.hasValue()) return t('A few plain steps to your first signals.');
    const view = this.guide.value();
    if (this.complete()) {
      return t('{progress}. Signals show on Today after each run.', { progress: this.progress() });
    }
    const next = currentStep(view);
    return next
      ? t('{progress}. Next: {step}.', {
          progress: this.progress(),
          step: t(stepCopy(next, view).title).toLowerCase(),
        })
      : `${this.progress()}.`;
  });
  protected readonly busy = signal<string | null>(null);

  // ---- form state -------------------------------------------------------------
  protected readonly portfolioName = signal(t('Paper portfolio'));
  protected readonly portfolioCash = signal(String(DEFAULT_PAPER_CASH));
  protected readonly listName = signal(t('My list'));
  protected readonly listTickers = signal<string[]>([]);
  /** Typed codes that matched no instrument: the list waits until they are fixed. */
  protected readonly listUnknown = signal<string[]>([]);
  /** D19: paper is for everyone, live stays with traders. */
  protected readonly liveNeedsTrader = COPY.D19;
  private readonly pickedMode = signal<'notify' | 'paper' | null>(null);
  /**
   * How a follow starts until the person picks: on Paper for someone with no
   * portfolio yet, since the guide opens one and no money moves. Anyone with
   * a portfolio starts on alerts, so a follow never trades it unasked.
   */
  protected readonly followMode = computed<'notify' | 'paper'>(
    () => this.pickedMode() ?? (this.portfolios.noBook() ? 'paper' : 'notify'),
  );
  /** One tap follows a strategy, so a long catalog folds behind Show all. */
  protected readonly allStrategies = signal(false);
  protected readonly strategyRows = computed(() => {
    const rows = this.strategies.hasValue() ? this.strategies.value() : [];
    return this.allStrategies() ? rows : rows.slice(0, SHORT_LIST);
  });
  protected readonly followPortfolio = signal('');
  /** The portfolio a Paper follow goes to: the one picked here, else the current one. */
  protected readonly followBook = computed(
    () => this.followPortfolio() || this.portfolios.current()?.id || '',
  );
  protected readonly formError = signal<string | null>(null);

  constructor() {
    void this.portfolios.load();
  }

  /** Optional steps say so in every state, so "2 of 3 done" adds up (F107). */
  protected tagWord(step: OnboardingStepView): string {
    if (step.state === 'done') return step.optional ? msg('Done, optional') : msg('Done');
    if (step.state === 'skipped') return msg('Skipped');
    return step.optional ? msg('Optional') : msg('To do');
  }

  protected toggle(step: OnboardingStepId): void {
    this.formError.set(null);
    this.open.update((current) => (current === step ? null : step));
  }

  protected async mark(step: OnboardingStepId, state: StepUpdate['state']): Promise<void> {
    await this.run(`mark-${step}`, async () => {
      this.guide.set(await this.api.setStep(step, state));
    });
  }

  /** Say what is wrong by the form, and go to the field. */
  private fail(id: string, message: string): void {
    this.formError.set(message);
    this.formFocus.fail(id);
  }

  protected async createPortfolio(event: Event): Promise<void> {
    event.preventDefault();
    const name = this.portfolioName().trim();
    const cash = Number(this.portfolioCash());
    if (!name) return this.fail('wp-name', t('Give the portfolio a name.'));
    if (!Number.isFinite(cash) || cash <= 0) {
      return this.fail('wp-cash', t('Starting cash must be a positive amount.'));
    }
    await this.run('portfolio', async () => {
      const made = await this.portfoliosApi.create({ name, initial_cash: cash });
      await this.portfolios.load(true);
      this.portfolios.select(made.id);
      this.toasts.success(t('Opened {name}.', { name: made.name }));
      this.guide.reload();
    });
  }

  /** The ticker fields, so a submit waits for typed codes to be checked first. */
  private readonly tickerFields = viewChildren(TickerInput);

  protected async createWatchlist(event: Event): Promise<void> {
    event.preventDefault();
    await settleTickerFields(this.tickerFields());
    const name = this.listName().trim();
    const tickers = this.listTickers();
    const unknown = this.listUnknown();
    if (!name) return this.fail('wd-name', t('Give the list a name.'));
    if (unknown.length) {
      return this.fail(
        'wd-tickers-input',
        unknown.length === 1
          ? t('No instrument matches {what}. Fix the spelling or remove it.', { what: unknown[0] })
          : t('No instrument matches {what}. Fix the spelling or remove them.', {
              what: unknown.join(', '),
            }),
      );
    }
    if (!tickers.length)
      return this.fail('wd-tickers-input', t('Add at least one ticker, like AAPL.US.'));
    await this.run('data', async () => {
      const made = await this.watchlistsApi.create({ name, tickers });
      await this.watchlists.load(true);
      this.toasts.success(
        t('Saved {name} with {count} tickers.', { name: made.name, count: made.tickers.length }),
      );
      this.guide.reload();
    });
  }

  protected pickMode(mode: 'notify' | 'paper'): void {
    this.pickedMode.set(mode);
  }

  protected async follow(st: StrategySummary): Promise<void> {
    if (this.busy()) return;
    const mode = this.followMode();
    const name = this.strategyName(st);
    await this.run('follow', async () => {
      let portfolio = this.followBook();
      // Paper with no portfolio yet: open one with the default cash (FR-01).
      if (mode === 'paper' && !portfolio) {
        const made = await this.portfoliosApi.create({
          name: t('Paper portfolio'),
          initial_cash: DEFAULT_PAPER_CASH,
        });
        await this.portfolios.load(true);
        this.portfolios.select(made.id);
        portfolio = made.id;
      }
      await this.subscriptionsApi.subscribe({
        strategy_id: st.id,
        mode,
        portfolio_id: mode === 'paper' ? portfolio : null,
      });
      // The portfolio just opened must not flip the choice for the next one.
      this.pickedMode.set(mode);
      this.toasts.success(
        mode === 'paper'
          ? t('Paper trading {name}.', { name })
          : t('Following {name} for signals.', { name }),
      );
      this.guide.reload();
    });
  }

  protected async close(): Promise<void> {
    await this.run('close', async () => {
      await this.api.setDismissed(true);
      await this.router.navigateByUrl('/');
    });
  }

  protected async reopen(): Promise<void> {
    await this.run('reopen', async () => {
      this.guide.set(await this.api.setDismissed(false));
    });
  }

  private async run(key: string, work: () => Promise<void>): Promise<void> {
    this.busy.set(key);
    this.formError.set(null);
    try {
      await work();
    } catch (err) {
      // Mutations are toasted by the error interceptor; keep the reason by the form too.
      if (err instanceof ApiError) this.formError.set(err.message);
    } finally {
      this.busy.set(null);
    }
  }
}
