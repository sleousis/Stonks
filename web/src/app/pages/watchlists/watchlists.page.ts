import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  linkedSignal,
  resource,
  signal,
  viewChildren,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { FormFocusService } from '../../core/forms/form-focus.service';
import { formatPercent, formatTime, formatWeekday } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { WatchlistView } from '../../api/models';
import { MarketService } from '../../api/market.service';
import { mapSettledLimit } from '../../core/http/map-limit';
import { WatchlistsService } from '../../api/watchlists.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ApiError } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { undoDelete } from '../../core/notify/undo';
import { WatchlistContextService } from '../../core/watchlists/watchlist-context.service';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { AssistantOrigin, assistantOrigins } from '../../shared/ui/assistant-origin';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { ValueText } from '../../shared/ui/value-text';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import { settleTickerFields } from '../ticker-settle';
import { formatPrice } from '../../core/format/format';
import { LivePricesService } from '../../core/live/live-prices.service';
import { LivePrice } from '../../shared/ui/live-price';
import { Sparkline } from '../../shared/chart/sparkline';
import { BusyButton } from '../../shared/ui/busy-button';
import { FirstView } from '../../shared/first-view';
import { MoveFocus } from '../../shared/ui/move-focus';

/** A ticker's last close, its day change and the last 60 closes. */
export interface TickerQuote {
  ticker: string;
  last: number | null;
  change: number | null;
  closes: number[];
  /** The prices' currency; null when the lake does not say (then no symbol shows). */
  currency: string | null;
  /** While the newest session is open: the previous close the change runs from. */
  since?: string | null;
}

/** The quote of one ticker from its recent daily bars (oldest first). */
export function quoteFrom(
  ticker: string,
  bars: readonly { close: number | null; adj_close?: number | null }[],
  currency: string | null = null,
  since: string | null = null,
): TickerQuote {
  const closes = bars
    .map((b) => b.adj_close ?? b.close)
    .filter((c): c is number => c != null && Number.isFinite(c));
  const last = closes.at(-1) ?? null;
  const prev = closes.length > 1 ? closes[closes.length - 2] : null;
  const change = last != null && prev ? last / prev - 1 : null;
  return { ticker, last, change, closes, currency, since };
}

/** The message that holds a save while typed codes match no instrument. */
export function unknownProblem(codes: readonly string[]): string | null {
  if (!codes.length) return null;
  return codes.length === 1
    ? t('No instrument matches {codes}. Fix the spelling or remove it.', { codes: codes[0] })
    : t('No instrument matches {codes}. Fix the spelling or remove them.', {
        codes: codes.join(', '),
      });
}

/** `/lab?tickers=A,B`: the lab forms start from these tickers. */
export function labLink(w: Pick<WatchlistView, 'tickers'>): { tickers: string } {
  return { tickers: w.tickers.join(',') };
}

/** Quotes loaded at first; a longer list offers the rest on a tap. */
export const QUOTE_MAX = 40;
/** Price reads in flight at once. */
const QUOTE_CONCURRENCY = 6;
/** The most tickers a list holds (the API's cap). */
export const LIST_MAX = 5000;

/**
 * Watchlists: your own named ticker lists (the watchlists API). Each opens in
 * the lab as a quick universe, each ticker opens its chart, Today and the
 * charts can show only one list, and every ticker field can add a list with
 * "Add from". A list is built with the same ticker field, so it can start
 * from an index, a universe or another list.
 */

@Component({
  selector: 'app-watchlists-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    FirstView,
    BusyButton,
    AssistantOrigin,
    GuardedSection,
    TranslatePipe,
    RouterLink,
    PageHeader,
    PageTabs,
    PermissionNote,
    LoadingState,
    EmptyState,
    ErrorState,
    LivePrice,
    Sparkline,
    TickerInput,
    DataTable,
    TableCell,
    ValueText,
  ],
  templateUrl: './watchlists.page.html',
  styleUrl: './watchlists.page.scss',
})
export class WatchlistsPage {
  private readonly api = inject(WatchlistsService);
  private readonly market = inject(MarketService);
  private readonly ctx = inject(WatchlistContextService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly formFocus = inject(FormFocusService);
  private readonly moveFocus = inject(MoveFocus);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly live = inject(LivePricesService);
  protected readonly session = inject(SessionService);

  protected readonly lists = resource({ loader: () => this.api.list() });
  /** Lists a chat made, for their Created by assistant line (CHAT-TOOL-10). */
  protected readonly origins = assistantOrigins('watchlist', () =>
    this.lists.hasValue() ? this.lists.value() : null,
  );
  protected readonly canEdit = computed(() => this.session.can('portfolio.manage'));

  /** The list shown: the one picked, else the first. */
  protected readonly selectedId = linkedSignal<WatchlistView[] | undefined, string | null>({
    source: () => (this.lists.hasValue() ? this.lists.value() : undefined),
    computation: (lists, previous) => {
      if (!lists?.length) return null;
      const kept = previous?.value && lists.some((l) => l.id === previous.value);
      return kept ? previous!.value : lists[0].id;
    },
  });
  protected readonly selected = computed(() => {
    const id = this.selectedId();
    return this.lists.hasValue() ? (this.lists.value().find((l) => l.id === id) ?? null) : null;
  });
  protected readonly tabs = computed<PageTab[]>(() =>
    this.lists.hasValue()
      ? this.lists.value().map((l) => ({ id: l.id, label: l.name, badge: l.tickers.length }))
      : [],
  );

  /** The picked list's tickers with their last close, day change and 60 closes. */
  /** How many of the list's tickers get a quote; a long list asks first. */
  protected readonly quoteLimit = linkedSignal({
    source: this.selectedId,
    computation: () => QUOTE_MAX,
  });

  protected readonly quotes = resource({
    params: () => this.selected()?.tickers.slice(0, this.quoteLimit()),
    loader: async ({ params: tickers }) => {
      // Six reads at a time: a list may hold hundreds of tickers.
      const settled = await mapSettledLimit(tickers, QUOTE_CONCURRENCY, async (t) => {
        const series = await this.market.bars({ ticker: t, interval: '1d', limit: 60 });
        return quoteFrom(t, series.bars, series.currency ?? null, series.day_change_since ?? null);
      });
      const rows = settled.map((r, i) =>
        r.status === 'fulfilled' ? r.value : quoteFrom(tickers[i], []),
      );
      return new Map(rows.map((r) => [r.ticker, r]));
    },
  });

  /** Loads quotes for every ticker in the picked list. */
  protected showAllQuotes(): void {
    this.quoteLimit.set(this.selected()?.tickers.length ?? QUOTE_MAX);
  }

  /** One row per ticker of the list, quoted or not yet. */
  protected readonly quoteRows = computed<TickerQuote[]>(() =>
    (this.selected()?.tickers ?? []).map((ticker) => {
      const row = this.quote(ticker);
      if (!row) return { ticker, last: null, change: null, closes: [], currency: null };
      const now = this.live.price(ticker);
      // A price newer than the last close leads, with its change since then.
      return now && now.state !== 'close' && now.change !== null
        ? { ...row, last: now.price, change: now.change, since: null }
        : row;
    }),
  );
  /** "since Mon 22:00": the exchange is still open, so the day is not over (REQ-UX-DATA-4). */
  protected sinceOf(q: TickerQuote): string {
    return q.since
      ? t('since {time}', { time: `${formatWeekday(q.since)} ${formatTime(q.since)}` })
      : '';
  }
  protected readonly dayText = (q: TickerQuote) => formatPercent(q.change, { signed: true });
  protected readonly price = formatPrice;
  protected readonly quoteKey = (q: TickerQuote) => q.ticker;
  protected readonly quoteColumns: TableColumn<TickerQuote>[] = [
    { key: 'ticker', label: msg('Ticker'), format: 'ticker', mobile: 'title', help: false },
    {
      key: 'last',
      label: msg('Last'),
      format: 'money',
      currency: (q) => q.currency,
      mobile: 'figure',
      // A live market figure: one row moving must not move the column.
      hoist: 'never',
      help: false,
      missing: (q) => this.missingPrice(q),
    },
    {
      key: 'change',
      label: msg('Day'),
      format: 'signedPercent',
      digits: 2,
      tone: true,
      mobile: 'figure',
      hoist: 'never',
      help: false,
    },
    {
      key: 'spark',
      label: msg('Last 60 days'),
      // Sorts by the change over the line it draws.
      value: (q) =>
        q.closes.length > 1 && q.closes[0] ? q.closes[q.closes.length - 1] / q.closes[0] - 1 : null,
      mobile: 'hide',
      hoist: 'never',
      help: false,
    },
  ];

  /**
   * Why a row has no price: past the quote limit ("Not loaded", press Show
   * all) or read with no data ("No price"). Null while the quotes load.
   */
  protected missingPrice(q: TickerQuote): string | null {
    if (!this.quotes.hasValue()) return null;
    return this.quotes.value().has(q.ticker) ? t('No price') : t('Not loaded');
  }

  protected quote(ticker: string): TickerQuote | null {
    return this.quotes.hasValue() ? (this.quotes.value().get(ticker) ?? null) : null;
  }

  protected readonly lead = t('Your own ticker lists, to chart, test and filter Today.');
  /** "3 lists, 24 tickers. Tech rose most today at +1.20%." */
  protected readonly standfirst = computed(() => {
    if (!this.lists.hasValue()) return this.lead;
    const lists = this.lists.value();
    if (!lists.length) {
      return t('Save the tickers you follow, then chart them or test them in the lab.');
    }
    const tickers = new Set(lists.flatMap((l) => l.tickers)).size;
    const head = `${lists.length === 1 ? t('1 list') : t('{n} lists', { n: lists.length })}, ${
      tickers === 1 ? t('1 ticker') : t('{n} tickers', { n: tickers })
    }.`;
    const list = this.selected();
    if (!list || !this.quotes.hasValue()) return `${head} ${t('Pick a list to see its day.')}`;
    const moves = [...this.quotes.value().values()].filter((q) => q.change != null);
    if (!moves.length) return `${head} ${t('No prices yet for {name}.', { name: list.name })}`;
    const up = moves.filter((q) => (q.change ?? 0) > 0).length;
    return `${head} ${t('In {name}, {up} of {total} rose in the last session.', {
      name: list.name,
      up,
      total: moves.length,
    })}`;
  });

  protected readonly newName = signal('');
  protected readonly maxTickers = LIST_MAX;
  protected readonly newTickers = signal<string[]>([]);
  /** Typed codes that matched no instrument: saving waits until they are fixed. */
  protected readonly newUnknown = signal<string[]>([]);
  protected readonly newError = signal<string | null>(null);
  protected readonly creating = signal(false);

  /** The list being edited, with its draft name and tickers. */
  protected readonly editing = signal<{ id: string; name: string; tickers: string[] } | null>(null);
  protected readonly editUnknown = signal<string[]>([]);
  protected readonly editError = signal<string | null>(null);
  protected readonly saving = signal(false);

  protected readonly labLink = labLink;
  /** The ticker fields, so a submit waits for typed codes to be checked first. */
  private readonly tickerFields = viewChildren(TickerInput);

  protected async create(event: Event): Promise<void> {
    event.preventDefault();
    await settleTickerFields(this.tickerFields());
    const name = this.newName().trim();
    const tickers = this.newTickers();
    if (!name) {
      this.formFocus.fail('wl-name', 'wl-new-error');
      return this.newError.set(t('Give the list a name.'));
    }
    const unknown = unknownProblem(this.newUnknown());
    if (unknown) {
      this.formFocus.fail('wl-tickers-input', 'wl-new-error');
      return this.newError.set(unknown);
    }
    this.creating.set(true);
    this.newError.set(null);
    try {
      const made = await this.api.create({ name, tickers });
      this.newName.set('');
      this.newTickers.set([]);
      this.toasts.success(t('Saved {name}.', { name: made.name }));
      this.refresh();
    } catch (err) {
      if (err instanceof ApiError) this.newError.set(err.message);
    } finally {
      this.creating.set(false);
    }
  }

  protected edit(w: WatchlistView): void {
    this.editError.set(null);
    this.editUnknown.set([]);
    this.editing.set({ id: w.id, name: w.name, tickers: [...w.tickers] });
    this.moveFocus.to(() =>
      this.host.nativeElement.querySelector<HTMLElement>(`#wl-edit-name-${CSS.escape(w.id)}`),
    );
  }

  /** Back to the list: the focus goes to its Edit button, where the form was opened. */
  protected closeEdit(): void {
    this.editing.set(null);
    this.moveFocus.to(() => this.host.nativeElement.querySelector<HTMLElement>('.edit-list'));
  }

  protected patchEdit(patch: Partial<{ name: string; tickers: string[] }>): void {
    this.editing.update((e) => (e ? { ...e, ...patch } : e));
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    await settleTickerFields(this.tickerFields());
    const e = this.editing();
    if (!e) return;
    const name = e.name.trim();
    if (!name) {
      this.formFocus.fail(`wl-edit-name-${e.id}`, 'wl-edit-error');
      return this.editError.set(t('Give the list a name.'));
    }
    const unknown = unknownProblem(this.editUnknown());
    if (unknown) {
      this.formFocus.fail(`wl-edit-tickers-${e.id}-input`, 'wl-edit-error');
      return this.editError.set(unknown);
    }
    this.saving.set(true);
    this.editError.set(null);
    try {
      const saved = await this.api.update(e.id, { name, tickers: e.tickers });
      this.closeEdit();
      this.toasts.success(t('Saved {name}.', { name: saved.name }));
      this.refresh();
    } catch (err) {
      if (err instanceof ApiError) this.editError.set(err.message);
    } finally {
      this.saving.set(false);
    }
  }

  protected async remove(w: WatchlistView): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Delete {name}?', { name: w.name }),
      message: t(
        'The list goes, and the price alerts that watch it stop. Your trades and strategies do not change. You can undo it right after.',
      ),
      confirmLabel: t('Delete list'),
      tone: 'danger',
    });
    if (!ok) return;
    try {
      await this.api.delete(w.id);
      if (this.ctx.selectedId() === w.id) this.ctx.select(null);
      this.toasts.success(
        t('Deleted {name}.', { name: w.name }),
        undefined,
        undoDelete(
          this.toasts,
          w.name,
          () => this.api.restore(w.id),
          () => this.refresh(),
        ),
      );
      this.refresh();
    } catch {
      // The error interceptor already showed the API's message.
    }
  }

  private refresh(): void {
    this.lists.reload();
    void this.ctx.load(true);
  }
}
