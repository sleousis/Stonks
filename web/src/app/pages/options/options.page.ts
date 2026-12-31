import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type Signal,
  computed,
  effect,
  inject,
  resource,
  signal,
} from '@angular/core';

import type { OptionChainRow, OptionPayoffView, OptionStructureView } from '../../api/models';
import { OptionsService } from '../../api/options.service';
import { formatDate, formatNumber, formatPrice } from '../../core/format/format';
import { queryState } from '../../core/router/url-state';
import { BusyButton } from '../../shared/ui/busy-button';
import { currencyLabel } from '../../shared/ui/data-table/cell-format';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { HelpTip } from '../../shared/ui/help-tip';
import { PageHeader } from '../../shared/ui/page-header';
import { type SegmentOption, Segmented } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { OptionRuns } from './option-runs';
import { OptionsBacktest } from './options-backtest';
import {
  type ChainCell,
  type ChainSide,
  type ChainSort,
  chainDigits,
  chainLayout,
  phoneColumnTerms,
  STRATEGY_PURPOSE,
  inTheMoney,
  optionsStrategyName,
  paramLabel,
  pricingModelsText,
  sortChainRows,
  structureLabel,
} from './options-view';
import { SessionService } from '../../core/auth/session.service';
import { DataPlanNote } from '../../shared/ui/data-plan-note';
import { PayoffDiagram } from './payoff-diagram';
import { CoveredCallsCard } from './covered-calls-card';
import { StressTable } from './stress-table';
import { VolTermCard } from './vol-term-card';
import { GuideLink } from '../../shared/ui/guide-link';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ResearchOnly } from '../../shared/ui/research-only';

const SIDES: SegmentOption<ChainSide>[] = [
  { value: 'both', label: msg('Both') },
  { value: 'calls', label: msg('Call options') },
  { value: 'puts', label: msg('Put options') },
];

/** Payoff inputs: days to expiry and the deltas a structure reads. */
interface PayoffForm {
  structure: string;
  values: Record<string, number | null>;
}

const DEFAULTS: Record<string, number> = {
  dte: 35,
  delta: 0.3,
  long_delta: 0.5,
  short_delta: 0.25,
  wing_delta: 0.05,
};

/**
 * Options research: a stored chain with our implied vol and Greeks, the
 * payoff of a structure picked from it, the options strategies and a
 * backtest runner. What a person starts here trades on paper.
 */
@Component({
  selector: 'app-options-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    GuardedSection,
    ResearchOnly,
    TranslatePipe,
    DataPlanNote,
    PageHeader,
    Segmented,
    HelpTip,
    LoadingState,
    ErrorState,
    EmptyState,
    PayoffDiagram,
    StressTable,
    VolTermCard,
    CoveredCallsCard,
    GuideLink,
    OptionRuns,
    OptionsBacktest,
  ],
  templateUrl: './options.page.html',
  styleUrl: './options.page.scss',
})
export class OptionsPage {
  private readonly api = inject(OptionsService);

  protected readonly sides = SIDES;
  protected readonly paramLabel = paramLabel;
  protected readonly structureLabel = structureLabel;
  protected readonly sharesHint = msg("Includes one contract's worth of shares held.");
  protected readonly strategyName = optionsStrategyName;
  protected readonly modelsText = pricingModelsText;
  private readonly session = inject(SessionService);
  protected readonly isAdmin = computed(() => this.session.can('operations.run'));
  /** The one command that loads chains, for admins on an empty page (REQ-ADV-OPTVIEW-14). */
  protected readonly loadCommand = 'uv run stonks options ingest --underlyings AAPL.US';

  protected readonly underlyings = resource({ loader: () => this.api.underlyings() });
  protected readonly strategies = resource({ loader: () => this.api.strategies() });
  protected readonly structures = resource({ loader: () => this.api.structures() });

  protected readonly underlying = signal('');
  protected readonly asOf = signal('');
  protected readonly expiry = signal('');
  /** The chain side, kept in the address (`?chain_side=puts`, REQ-UX-NAV-12). */
  protected readonly side = queryState<ChainSide>('chain_side', 'both', ['both', 'calls', 'puts']);

  protected readonly chain = resource({
    params: () =>
      this.underlying()
        ? { underlying: this.underlying(), asOf: this.asOf(), expiry: this.expiry() }
        : undefined,
    loader: ({ params }) => this.api.chain(params.underlying, params.asOf, params.expiry),
  });

  /** The mirrored chain's columns: calls, the strike, puts. */
  protected readonly layout = computed(() => chainLayout(this.side(), this.allColumns()));
  /** Bid, ask, IV and delta by default; More columns adds the Greeks and open interest (F74). */
  protected readonly allColumns = signal(false);
  /** The explained columns a phone keeps, listed under the chain. */
  protected readonly phoneTerms = computed(() => phoneColumnTerms(this.side()));
  /** The screen size, for the Calls and Puts headers' span. */
  protected readonly screen = screenSize();
  /** Columns under Calls and under Puts at this screen size: one header each. */
  protected readonly groupSpan = computed(() => {
    const screen = this.screen();
    if (screen === 'phone') return this.phoneCount();
    if (screen === 'tablet') return this.tabletCount();
    return this.layout().puts.length;
  });
  /** One precision per column over the expiry's rows. */
  protected readonly digits = computed(() => {
    const rows = this.chain.hasValue() ? this.chain.value().rows : [];
    const { calls, puts } = this.layout();
    return new Map([...calls, ...puts].map((c) => [c.key, chainDigits(rows, c)]));
  });
  /** The chain's currency, for money on the stress grid. */
  protected readonly chainCurrency = computed(() =>
    this.chain.hasValue() ? (this.chain.value().currency ?? null) : null,
  );

  /** Bid and ask are in the chain's currency, named once under their header. */
  protected readonly currencySub = computed(() => {
    const code = this.chainCurrency();
    return code ? currencyLabel(code) : null;
  });
  /** Columns each side keeps on phones (bid, ask, delta). */
  protected readonly phoneCount = computed(() => this.layout().puts.filter((c) => c.phone).length);
  /** Columns each side keeps on tablets when both sides show (bid, ask, IV, delta). */
  protected readonly tabletCount = computed(
    () => this.layout().puts.filter((c) => c.tablet).length,
  );
  /** The rows by strike, with the underlying's price marked between two strikes. */
  protected readonly chainRows = computed(() => {
    if (!this.chain.hasValue()) return [];
    const { rows: raw, spot } = this.chain.value();
    const sort = this.chainSort();
    const { calls, puts } = this.layout();
    const rows = sortChainRows(raw, sort, [...calls, ...puts]);
    // The price line sits between two strikes only while rows run by strike, low to high.
    const byStrike = !sort || (sort.key === 'strike' && sort.dir === 'asc');
    let marked = !byStrike || spot === null || spot === undefined;
    return rows.map((row: OptionChainRow) => {
      const spotBefore = !marked && row.strike >= (spot as number);
      if (spotBefore) marked = true;
      return { row, spotBefore };
    });
  });
  protected readonly itm = inTheMoney;

  /** The column the chain is sorted by, or null for the strike order (old sortable table). */
  protected readonly chainSort = signal<ChainSort | null>(null);
  /** Said to screen readers after each sort. */
  protected readonly sortMessage = signal('');

  /** `aria-sort` for a header: the strike counts as sorted while no other column is. */
  protected ariaSort(key: string): 'ascending' | 'descending' | null {
    const sort = this.chainSort() ?? (key === 'strike' ? { key, dir: 'asc' as const } : null);
    if (!sort || sort.key !== key) return null;
    return sort.dir === 'asc' ? 'ascending' : 'descending';
  }

  /** Numbers sort high to low first, the strike low to high; a second press flips it. */
  protected toggleSort(key: string, label: string): void {
    const current = this.chainSort() ?? { key: 'strike', dir: 'asc' as const };
    const first: ChainSort['dir'] = key === 'strike' ? 'asc' : 'desc';
    const dir: ChainSort['dir'] =
      current.key === key ? (current.dir === 'asc' ? 'desc' : 'asc') : first;
    this.chainSort.set({ key, dir });
    this.sortMessage.set(
      dir === 'asc'
        ? t('Sorted by {column}, ascending', { column: t(label) })
        : t('Sorted by {column}, descending', { column: t(label) }),
    );
  }

  /** The header's visible words: "bid" under Calls, the short form for IV. */
  protected shortLabel(col: ChainCell): string {
    return col.prefix ? col.label.slice(col.prefix.length + 1) : col.label;
  }

  protected strikeText(strike: number): string {
    return formatNumber(strike, { digits: 2 });
  }

  protected spotText(spot: number | null | undefined): string {
    return spot === null || spot === undefined ? '' : formatPrice(spot, this.chainCurrency());
  }

  /** "AAA.US at 97.04. 14 strikes, expiry in 42 days." */
  protected readonly standfirst = computed(() => {
    if (!this.chain.hasValue()) {
      return t(
        'Look at option prices, test option strategies on past prices and run them on paper.',
      );
    }
    const c = this.chain.value();
    const head =
      c.spot === null || c.spot === undefined
        ? this.underlying()
        : t('{underlying} at {price}', {
            underlying: this.underlying(),
            price: this.spotText(c.spot),
          });
    const days = c.days_to_expiry;
    const strikes = c.rows.length === 1 ? t('1 strike') : t('{n} strikes', { n: c.rows.length });
    const expiry =
      days === 1 ? t('expiry in 1 day') : t('expiry in {days} days', { days: days ?? '' });
    return `${head}. ${strikes}, ${expiry}.`;
  });

  protected readonly payoffForm = signal<PayoffForm>({ structure: '', values: {} });
  /** An optional day before expiry to value the structure on ('' for none). */
  protected readonly valueDate = signal('');
  protected readonly payoff = signal<OptionPayoffView | null>(null);
  protected readonly payoffError = signal<unknown>(null);
  protected readonly drawing = signal(false);

  protected readonly structure = computed<OptionStructureView | null>(() => {
    if (!this.structures.hasValue()) return null;
    return this.structures.value().find((s) => s.name === this.payoffForm().structure) ?? null;
  });

  constructor() {
    // Open the first stored underlying, and the first structure.
    effect(() => {
      if (this.underlyings.hasValue() && !this.underlying()) {
        const first = this.underlyings.value()[0];
        if (first) this.underlying.set(first.underlying);
      }
    });
    effect(() => {
      if (this.structures.hasValue() && !this.payoffForm().structure) {
        const first = this.structures.value()[0];
        if (first) this.pickStructure(first.name);
      }
    });
  }

  protected pickUnderlying(value: string): void {
    this.underlying.set(value);
    this.expiry.set('');
    this.payoff.set(null);
  }

  protected pickDay(value: string): void {
    this.asOf.set(value);
    this.expiry.set('');
    this.payoff.set(null);
  }

  protected chainTitle(asOf: string, spot: number | null | undefined): string {
    const values = { underlying: this.underlying(), date: formatDate(asOf) };
    return spot === null || spot === undefined
      ? t('{underlying} on {date}', values)
      : t('{underlying} on {date}, price {price}', {
          ...values,
          price: formatPrice(spot, this.chainCurrency()),
        });
  }

  /** A chain more than three trading days old says so (REQ-ADV-OPTDATA-14). */
  protected staleLine(asOf: string, days: number): string {
    return t('These quotes are from {date}, {n} trading days ago. Prices may have moved since.', {
      date: formatDate(asOf),
      n: days,
    });
  }

  protected pickStructure(name: string): void {
    const s = this.structures.hasValue()
      ? this.structures.value().find((x) => x.name === name)
      : undefined;
    const values: Record<string, number | null> = {};
    for (const p of s?.params ?? []) values[p] = DEFAULTS[p] ?? null;
    this.payoffForm.set({ structure: name, values });
    this.payoff.set(null);
    this.payoffError.set(null);
  }

  protected setParam(name: string, raw: string): void {
    const n = raw.trim() === '' ? null : Number(raw);
    this.payoffForm.update((f) => ({
      ...f,
      values: { ...f.values, [name]: n === null || Number.isNaN(n) ? null : n },
    }));
  }

  protected structureList(names: readonly string[]): string {
    return names.map(structureLabel).join(', ');
  }

  /** What a strategy is for in one line; the structures it uses when no line is known. */
  protected purpose(id: string, structures: readonly string[]): string {
    const line = STRATEGY_PURPOSE[id];
    return line ? t(line) : this.structureList(structures);
  }

  protected isDte(name: string): boolean {
    return name === 'dte';
  }

  async drawPayoff(): Promise<void> {
    const f = this.payoffForm();
    if (!f.structure || !this.underlying()) return;
    const values = Object.fromEntries(
      Object.entries(f.values).filter(([, v]) => v !== null && v !== undefined),
    );
    this.drawing.set(true);
    this.payoffError.set(null);
    try {
      const view = await this.api.payoff({
        underlying: this.underlying(),
        as_of: this.asOf() || null,
        structure: f.structure,
        ...values,
        ...(this.valueDate() ? { priced_on: this.valueDate() } : {}),
      });
      this.payoff.set(view);
    } catch (err) {
      this.payoff.set(null);
      this.payoffError.set(err);
    } finally {
      this.drawing.set(false);
    }
  }
}

/** "phone", "tablet" or "desktop" from the layout breakpoints, kept current. */
function screenSize(): Signal<'phone' | 'tablet' | 'desktop'> {
  const size = signal<'phone' | 'tablet' | 'desktop'>('desktop');
  const media = globalThis.matchMedia;
  if (typeof media !== 'function') return size;
  const phone = media('(max-width: 767.98px)');
  const tablet = media('(max-width: 1099.98px)');
  const read = () => size.set(phone.matches ? 'phone' : tablet.matches ? 'tablet' : 'desktop');
  read();
  phone.addEventListener?.('change', read);
  tablet.addEventListener?.('change', read);
  inject(DestroyRef).onDestroy(() => {
    phone.removeEventListener?.('change', read);
    tablet.removeEventListener?.('change', read);
  });
  return size;
}
