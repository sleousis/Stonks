import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  computed,
  effect,
  inject,
  linkedSignal,
  resource,
  signal,
  viewChild,
} from '@angular/core';
import { Router } from '@angular/router';

import type { InstrumentView, Job } from '../../../api/models';
import { SearchService } from '../../../api/search.service';
import { SessionService } from '../../../core/auth/session.service';
import { CommandRegistry, commandScore } from '../../../core/commands/command-registry';
import { searchWords } from '../../../core/commands/search-words';
import { ShortcutsService } from '../../../core/commands/shortcuts.service';
import { formatAgo } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ToastService } from '../../../core/notify/toast.service';
import { jobLabel } from '../../../core/schedule/job-labels';
import { WatchlistContextService } from '../../../core/watchlists/watchlist-context.service';
import { strategyKindName } from '../../../pages/strategies/strategy-format';
import { statusWord } from '../../governance-labels';

export interface PaletteItem {
  id: string;
  group: string;
  label: string;
  detail?: string;
  hint?: string;
  run: () => void | Promise<void>;
}

interface Section {
  group: string;
  items: (PaletteItem & { index: number })[];
}

const DEBOUNCE_MS = 150;
const PER_GROUP = 6;

/** Where a job's results are shown, by job kind. */
export function jobPath(kind: string): string {
  if (kind.includes('tick')) return '/orders/ticks';
  if (kind.includes('backtest') || kind.includes('lab')) return '/lab';
  if (kind.includes('ingest')) return '/data';
  return '/';
}

/** Background job kinds that are not scheduled actions. */
const JOB_KIND_LABELS: Readonly<Record<string, string>> = {
  backtest: msg('Backtest'),
  lab_run: msg('Lab run'),
  ingest: msg('Data update'),
};

/** A background job's kind in trader words (UX-41): "Trading run", never "Tick". */
export function jobKindLabel(kind: string): string {
  const known = JOB_KIND_LABELS[kind];
  return known ? t(known) : jobLabel({ action: kind, name: kind });
}

function jobStrategy(job: Job): string | null {
  const ref = job.params['strategy'] as { strategy_id?: string; class_path?: string } | undefined;
  return ref?.strategy_id ?? (ref?.class_path ? kindName(ref.class_path) : null);
}

/** "Momentum strategy" from a class path, never the class path itself. */
function kindName(classPath: string): string {
  return strategyKindName(classPath.replace(/:/g, '.'));
}

/**
 * Ctrl+K / Cmd+K search across pages, actions, strategies, tickers and
 * recent jobs. A modal <dialog> (focus stays inside; Escape closes) with the
 * ARIA combobox pattern: the input owns a listbox and points at the active
 * option with aria-activedescendant, so focus never leaves the input.
 * Mounted once, in the shell; opened through ShortcutsService.
 */
@Component({
  selector: 'app-command-palette',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  templateUrl: './command-palette.html',
  styleUrl: './command-palette.scss',
})
export class CommandPalette {
  private readonly shortcuts = inject(ShortcutsService);
  private readonly registry = inject(CommandRegistry);
  private readonly search = inject(SearchService);
  private readonly router = inject(Router);
  private readonly doc = inject(DOCUMENT);
  private readonly session = inject(SessionService);
  private readonly lists = inject(WatchlistContextService);
  private readonly toasts = inject(ToastService);

  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');
  private readonly input = viewChild.required<ElementRef<HTMLInputElement>>('input');

  protected readonly open = this.shortcuts.paletteOpen;
  protected readonly query = signal('');
  private readonly debounced = signal('');
  private returnFocus: HTMLElement | null = null;

  protected readonly strategies = resource({
    params: () => (this.open() ? {} : undefined),
    loader: () => this.search.strategies(),
  });
  protected readonly jobs = resource({
    params: () => (this.open() ? {} : undefined),
    loader: () => this.search.recentJobs(),
  });
  protected readonly tickers = resource({
    params: () => {
      const q = this.debounced().trim();
      return this.open() && q.length > 0 ? { q } : undefined;
    },
    loader: ({ params }) => {
      // Your lists, so a ticker can be watched from here (REQ-UX-NAV-10).
      if (this.session.can('portfolio.manage')) void this.lists.load();
      return this.search.instruments(params.q);
    },
  });

  protected readonly sections = computed<Section[]>(() => {
    const q = this.query().trim();
    const groups: [string, PaletteItem[]][] = q
      ? [
          [msg('Pages'), this.commandItems('Pages', q)],
          [msg('Actions'), this.commandItems('Actions', q)],
          [msg('Strategies'), this.strategyItems(q)],
          [msg('Tickers'), this.tickerItems()],
          [msg('Recent jobs'), this.jobItems(q)],
        ]
      : [
          [msg('Actions'), this.commandItems('Actions', '')],
          [msg('Recent jobs'), this.jobItems('')],
          [msg('Pages'), this.commandItems('Pages', '')],
        ];
    let index = 0;
    return groups
      .filter(([, items]) => items.length > 0)
      .map(([group, items]) => ({
        group,
        items: items.slice(0, PER_GROUP).map((item) => ({ ...item, index: index++ })),
      }));
  });

  protected readonly flat = computed(() => this.sections().flatMap((s) => s.items));
  protected readonly active = linkedSignal({ source: this.flat, computation: () => 0 });
  protected readonly activeId = computed(() => {
    const item = this.flat()[this.active()];
    return item ? this.optionId(item.index) : null;
  });

  /** One line under the input: what is still loading or failed. */
  protected readonly status = computed(() => {
    const q = this.query().trim();
    if (q && (this.tickers.isLoading() || this.debounced().trim() !== q)) return t('Searching…');
    const failed = [
      this.strategies.error() ? t('strategies') : null,
      q && this.tickers.error() ? t('tickers') : null,
      this.jobs.error() ? t('jobs') : null,
    ].filter(Boolean);
    if (failed.length) {
      return t('Could not load {what}. Check the API on Health.', {
        what: failed.join(t(' and ')),
      });
    }
    return '';
  });

  protected readonly announcement = computed(() => {
    const n = this.flat().length;
    if (!this.query().trim()) return '';
    return n === 0 ? t('No results') : n === 1 ? t('1 result') : t('{n} results', { n });
  });

  constructor() {
    effect(() => {
      const el = this.dialog().nativeElement;
      if (this.open()) {
        if (!el.open) {
          const focused = this.doc.activeElement;
          this.returnFocus = focused instanceof HTMLElement ? focused : null;
          // Keys typed while the palette was loading are not lost (p5).
          const early = this.shortcuts.takeTypeahead();
          this.query.set(early);
          this.debounced.set(early);
          el.showModal?.();
          if (!el.showModal) el.setAttribute('open', '');
          const input = this.input().nativeElement;
          input.value = early;
          input.focus();
        }
      } else if (el.open) {
        el.close?.();
        if (!el.close) el.removeAttribute('open');
      }
    });

    effect((onCleanup) => {
      const q = this.query();
      const timer = setTimeout(() => this.debounced.set(q), DEBOUNCE_MS);
      onCleanup(() => clearTimeout(timer));
    });
  }

  protected optionId(index: number): string {
    return `palette-option-${index}`;
  }

  protected onInput(value: string): void {
    this.query.set(value);
  }

  protected onKeydown(event: KeyboardEvent): void {
    const count = this.flat().length;
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        if (count) this.active.set((this.active() + 1) % count);
        this.scrollActive();
        break;
      case 'ArrowUp':
        event.preventDefault();
        if (count) this.active.set((this.active() - 1 + count) % count);
        this.scrollActive();
        break;
      case 'PageDown':
        event.preventDefault();
        if (count) this.active.set(count - 1);
        this.scrollActive();
        break;
      case 'PageUp':
        event.preventDefault();
        this.active.set(0);
        this.scrollActive();
        break;
      case 'Enter': {
        event.preventDefault();
        const item = this.flat()[this.active()];
        if (item) void this.choose(item);
        break;
      }
    }
  }

  protected async choose(item: PaletteItem): Promise<void> {
    this.close();
    await item.run();
  }

  protected close(): void {
    this.open.set(false);
  }

  /** Native close (Escape, or close()): sync state and put focus back. */
  protected onClosed(): void {
    this.open.set(false);
    const target = this.returnFocus;
    this.returnFocus = null;
    if (target?.isConnected && this.doc.activeElement === this.doc.body) target.focus();
  }

  /** Click on the backdrop (the dialog element itself) closes. */
  protected onDialogClick(event: MouseEvent): void {
    if (event.target === this.dialog().nativeElement) this.close();
  }

  private scrollActive(): void {
    const id = this.activeId();
    if (!id) return;
    this.doc.getElementById(id)?.scrollIntoView?.({ block: 'nearest' });
  }

  private commandItems(group: 'Pages' | 'Actions', q: string): PaletteItem[] {
    return this.registry
      .available()
      .filter((c) => c.group === group)
      .map((c) => ({ c, score: score(q, c.label, searchWords(c)) }))
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score)
      .map(({ c }) => ({
        id: c.id,
        group,
        label: t(c.label),
        detail: c.detail ? t(c.detail) : undefined,
        hint: c.hint,
        run: c.run,
      }));
  }

  private strategyItems(q: string): PaletteItem[] {
    if (!this.strategies.hasValue()) return [];
    return this.strategies
      .value()
      .items.map((s) => ({
        s,
        score: commandScore(q, s.id, [kindName(s.class_path), statusWord(s.status)]),
      }))
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score)
      .map(({ s }) => ({
        id: `strategy.${s.id}`,
        group: msg('Strategies'),
        label: s.id,
        detail: `${statusWord(s.status)} · ${kindName(s.class_path)}`,
        run: () => void this.router.navigate(['/strategies', s.id]),
      }));
  }

  private tickerItems(): PaletteItem[] {
    if (!this.tickers.hasValue()) return [];
    const watch = this.session.can('portfolio.manage');
    const list = this.lists.target()?.name ?? t('a new watchlist');
    return this.tickers.value().items.flatMap((i: InstrumentView) => {
      const open: PaletteItem = {
        id: `ticker.${i.id}`,
        group: msg('Tickers'),
        label: i.id,
        detail: [i.name, i.exchange].filter(Boolean).join(' · ') || undefined,
        // Charts is every trader's page for a ticker; Data is the admins' (F68).
        run: () => void this.router.navigate(['/charts', i.id]),
      };
      if (!watch || this.lists.watching(i.id)) return [open];
      // One tap to watch from anywhere (REQ-UX-NAV-10, ux-ease flow 6).
      const add: PaletteItem = {
        id: `watch.${i.id}`,
        group: msg('Tickers'),
        label: t('Watch {ticker}', { ticker: i.id }),
        detail: t('Add to {list}', { list }),
        run: () => this.watchTicker(i.id),
      };
      return [open, add];
    });
  }

  /** The palette is closed by now, so a toast says what became of the tap. */
  private async watchTicker(ticker: string): Promise<void> {
    try {
      const { list } = await this.lists.toggleWatch(ticker);
      this.toasts.success(t('{ticker} added to {list}', { ticker, list }));
    } catch {
      this.toasts.error(t('Your watchlist did not change. Try again.'));
    }
  }

  private jobItems(q: string): PaletteItem[] {
    if (!this.jobs.hasValue()) return [];
    return this.jobs
      .value()
      .items.map((j) => {
        const label = jobKindLabel(j.kind);
        const strategy = jobStrategy(j);
        const title = strategy ? `${label}: ${strategy}` : label;
        return { j, title, score: commandScore(q, title, [j.id, j.kind, j.status]) };
      })
      .filter((x) => x.score > 0)
      .map(({ j, title }) => ({
        id: `job.${j.id}`,
        group: msg('Recent jobs'),
        label: title,
        detail: `${t(capitalize(j.status))} · ${formatAgo(j.created_at)}`,
        run: () => void this.router.navigateByUrl(jobPath(j.kind)),
      }));
  }
}

/** Found by the words on screen and by the English ones (REQ-UX-NAV-14). */
function score(q: string, label: string, keywords: readonly string[]): number {
  return commandScore(q, t(label), [label, ...keywords, ...keywords.map((k) => t(k))]);
}

function capitalize(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}
