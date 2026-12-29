import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
  viewChild,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { InsightsService } from '../../../api/insights.service';
import type { TogetherRequest } from '../../../api/models';
import { WatchlistsService } from '../../../api/watchlists.service';
import { formatDate, formatPercent, isoDay } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../../core/portfolio/portfolio-context.service';
import { BookStamp } from '../../../shared/ui/book-stamp';
import { keepLatest } from '../../../shared/ui/data-table/keep-latest';
import { StaleNote } from '../../../shared/ui/figure-notes';
import { GuardedSection } from '../../../shared/ui/guarded-section';
import { NoBook, bookState } from '../../../shared/ui/no-book';
import { PageHeader } from '../../../shared/ui/page-header';
import { Segmented, type SegmentOption } from '../../../shared/ui/segmented';
import { StatTile } from '../../../shared/ui/stat-tile';
import { EmptyState, ErrorState, LoadingState } from '../../../shared/ui/states';
import { InsightsNav } from '../insights-nav';
import { AlikeGrid } from './alike-grid';
import { AmountLines } from './amount-lines';
import { BasketTry, type Span } from './basket-try';
import { CompanyRiskTable } from './company-risk';
import { PairList } from './pair-list';
import { RiskLedger, listed } from './risk-ledger';
import { type TypedName, betsText, parseNames, serializeNames, verdict } from './together-model';

type Kind = NonNullable<TogetherRequest['source']>;
type Period = NonNullable<TogetherRequest['period']>;

const KINDS: readonly SegmentOption<Kind>[] = [
  { value: 'portfolio', label: msg('Your portfolio') },
  { value: 'watchlist', label: msg('A watchlist') },
  { value: 'list', label: msg('Names you type') },
];
const PERIODS: readonly SegmentOption<Period>[] = [
  { value: '3m', label: '3M' },
  { value: '6m', label: '6M' },
  { value: '1y', label: '1Y' },
  { value: '3y', label: '3Y' },
  { value: '5y', label: '5Y' },
];
const DAY = /^\d{4}-\d{2}-\d{2}$/;

const FALLBACK = msg(
  'See which holdings move alike, who carries the risk, and what a purchase would change.',
);
const NEED_TWO = msg('Add at least two names.');
const ALL_OR_NONE = msg('Give an amount for every name, or leave them all empty.');

/**
 * What moves together and what carries the risk (REQ-BOOKS-TOG-1): the
 * picked portfolio, a watchlist or typed names, over the days the person
 * picks. The ledger leads (what acts like one, money against risk), then how
 * alike each two are, the companies inside funds and a basket to try. What
 * is asked sits in the address, so a link opens the same view.
 */
@Component({
  selector: 'app-together-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    TranslatePipe,
    RouterLink,
    PageHeader,
    BookStamp,
    InsightsNav,
    Segmented,
    StatTile,
    StaleNote,
    NoBook,
    EmptyState,
    ErrorState,
    LoadingState,
    AmountLines,
    RiskLedger,
    AlikeGrid,
    PairList,
    CompanyRiskTable,
    BasketTry,
  ],
  templateUrl: './together.page.html',
  styleUrl: './together.page.scss',
})
export class TogetherPage {
  private readonly api = inject(InsightsService);
  private readonly watchlistsApi = inject(WatchlistsService);
  private readonly portfolioCtx = inject(PortfolioContextService);
  private readonly router = inject(Router);

  /** The address: `?of=watchlist&list=ID`, `?of=list&names=A.US:500,B.US`, `period`, `from`, `to`. */
  readonly of = input<string>();
  readonly list = input<string>();
  readonly names = input<string>();
  readonly period = input<string>();
  readonly from = input<string>();
  readonly to = input<string>();

  protected readonly kinds = KINDS;
  protected readonly periods = PERIODS;
  protected readonly today = isoDay();

  protected readonly kind = computed<Kind>(
    () => KINDS.find((k) => k.value === this.of())?.value ?? 'portfolio',
  );
  protected readonly dates = computed(() => ({
    from: DAY.test(this.from() ?? '') ? this.from() : undefined,
    to: DAY.test(this.to() ?? '') ? this.to() : undefined,
  }));
  protected readonly ownDates = computed(() => !!(this.dates().from ?? this.dates().to));
  protected readonly datesOpen = linkedSignal(() => this.ownDates());
  protected readonly pickedPeriod = computed(
    () => PERIODS.find((p) => p.value === this.period())?.value ?? '1y',
  );
  /** No period is marked while the person's own first day is in use. */
  protected readonly shownPeriod = computed(() =>
    this.dates().from ? ('' as Period) : this.pickedPeriod(),
  );
  protected readonly dateProblem = computed(() => {
    const { from, to } = this.dates();
    return from && from >= (to ?? this.today)
      ? msg('The first day must come before the last.')
      : null;
  });
  protected readonly span = computed<Span>(() => {
    const { from, to } = this.dates();
    return { period: this.pickedPeriod(), start: from ?? null, as_of: to ?? null };
  });

  protected readonly book = computed(() => bookState(this.portfolioCtx));
  protected readonly portfolioId = computed(() => this.portfolioCtx.selectedId());

  protected readonly lists = resource({
    params: () => (this.kind() === 'watchlist' ? true : undefined),
    loader: () => this.watchlistsApi.list(true),
  });
  protected readonly listId = computed(() => {
    const all = this.lists.hasValue() ? this.lists.value() : [];
    return (all.find((w) => w.id === this.list()) ?? all.find((w) => w.tickers.length))?.id;
  });

  /** Names being typed; the address holds the ones in use. */
  protected readonly typed = linkedSignal<TypedName[]>(() => parseNames(this.names()));
  private readonly lines = viewChild(AmountLines);
  protected readonly typedProblem = signal<string | null>(null);

  private readonly question = computed<TogetherRequest | undefined>(() => {
    if (this.dateProblem()) return undefined;
    const span = this.span();
    switch (this.kind()) {
      case 'portfolio':
        return this.book() === 'ready' ? { source: 'portfolio', ...span } : undefined;
      case 'watchlist':
        return this.listId()
          ? { source: 'watchlist', watchlist_id: this.listId(), ...span }
          : undefined;
      case 'list': {
        const names = parseNames(this.names());
        return names.length > 1 ? { source: 'list', names, ...span } : undefined;
      }
    }
  });
  protected readonly data = resource({
    params: () => {
      const body = this.question();
      return body ? { portfolio: this.portfolioCtx.selectedId(), body } : undefined;
    },
    loader: ({ params }) => this.api.together(params.body),
  });
  /** A new period keeps the old figures, dimmed. Another portfolio or list clears them. */
  private readonly subject = computed(() =>
    [this.kind(), this.portfolioCtx.selectedId(), this.listId(), this.names()].join('|'),
  );
  private readonly latest = keepLatest(this.data, this.subject);
  protected readonly view = computed(() => (this.question() ? this.latest() : undefined));

  protected readonly standfirst = computed(() => {
    const v = this.view();
    return (v ? verdict(v) : null) ?? t(FALLBACK);
  });
  protected readonly bets = computed(() => {
    const bets = this.view()?.whole.independent_bets;
    return bets == null ? null : betsText(bets);
  });
  protected readonly betsOf = computed(() => {
    const n = this.view()?.whole.holdings ?? 0;
    return n === 1 ? t('from 1 holding') : t('from {n} holdings', { n });
  });
  protected readonly largestOf = computed(() => {
    const v = this.view();
    const top = v?.holdings.find((h) => h.ticker === v.whole.largest);
    return top
      ? t('{risk} of the risk, {money} of the money', {
          risk: this.pct(top.risk_share),
          money: this.pct(top.money_share),
        })
      : null;
  });
  protected readonly daysOf = computed(() => {
    const v = this.view();
    return v?.first_day && v.last_day
      ? t('{start} to {end}', { start: formatDate(v.first_day), end: formatDate(v.last_day) })
      : null;
  });

  /** What stands behind the figures, one fact to a line. */
  protected readonly facts = computed<string[]>(() => {
    const v = this.view();
    if (!v?.first_day) return [];
    const out = [
      t('Only days on which every name has a price are compared, with dividends and splits in.'),
    ];
    if (v.converted.length) {
      out.push(
        t('Prices in {from} are turned into {to} with the rate of each day.', {
          from: listed(v.converted),
          to: v.currency,
        }),
      );
    }
    if (v.currency_assumed.length) {
      out.push(
        t('No currency is stored for {names}, so {currency} is assumed.', {
          names: listed(v.currency_assumed),
          currency: v.currency,
        }),
      );
    }
    if (v.limited_by.length) {
      out.push(
        t('The days start on {day}, because nothing earlier is stored for {names}.', {
          day: formatDate(v.first_day),
          names: listed(v.limited_by),
        }),
      );
    }
    if (v.equal_money) out.push(t('The same money is counted in each name.'));
    if (v.different_hours) {
      out.push(
        t(
          'Some of these markets close hours apart, so by the day they look less alike than they are.',
        ),
      );
    }
    // With a company table the note stands under it.
    if (!v.companies.length && v.funds_without_list.length) {
      out.push(
        t('Not split, no list of what they own: {funds}.', {
          funds: v.funds_without_list.join(', '),
        }),
      );
    }
    if (v.names_left) {
      out.push(
        v.names_left === 1
          ? t('1 more name of the list was not read.')
          : t('{n} more names of the list were not read.', { n: v.names_left }),
      );
    }
    return out;
  });
  protected readonly staleText = msg(
    'The last price behind these figures is more than one trading day old.',
  );

  constructor() {
    void this.portfolioCtx.load();
    // A problem with typed names goes once they change.
    effect(() => {
      this.typed();
      this.typedProblem.set(null);
    });
  }

  protected pct(value: number | null | undefined): string {
    return formatPercent(value, { digits: 1 });
  }

  protected setKind(kind: Kind): void {
    this.go({ of: kind === 'portfolio' ? null : kind });
  }
  protected setList(id: string): void {
    this.go({ list: id });
  }
  protected setPeriod(period: Period): void {
    this.go({ period: period === '1y' ? null : period, from: null });
  }
  protected setDate(which: 'from' | 'to', value: string): void {
    this.go({ [which]: value || null });
  }
  protected toggleDates(): void {
    const open = !this.datesOpen();
    this.datesOpen.set(open);
    if (!open && this.ownDates()) this.go({ from: null, to: null });
  }

  protected async compareNames(event: Event): Promise<void> {
    event.preventDefault();
    const unknown = await this.lines()?.problem();
    const names = this.typed();
    const withAmount = names.filter((n) => n.amount).length;
    const mixed = withAmount > 0 && withAmount < names.length;
    const missing = names.length < 2 ? NEED_TWO : mixed ? ALL_OR_NONE : null;
    this.typedProblem.set(unknown ?? (missing && t(missing)));
    if (!this.typedProblem()) this.go({ names: serializeNames(names) });
  }

  private go(queryParams: Record<string, string | null>): void {
    void this.router.navigate([], {
      queryParams,
      queryParamsHandling: 'merge',
      replaceUrl: true,
      // Stay at the control: by default every navigation goes to the top.
      scroll: 'manual',
    });
  }
}
