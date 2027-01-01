import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  resource,
  type Resource,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { DOCUMENT } from '@angular/common';
import { ActivatedRoute, RouterLink } from '@angular/router';

import type {
  MetricView,
  SavedScreenView,
  ScreenPresetView,
  ScreenResult,
  ScreenRow,
  ScreenRunRequest,
  ScreenSize,
  ScreenSpec,
  ScreenUniverseView,
} from '../../api/models';
import { DataCoverageService } from '../../shared/ui/data-plan-note';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { exchangeLabel } from '../data/data-labels';
import { HelpTip } from '../../shared/ui/help-tip';
import { JobsApiService } from '../../api/jobs-api.service';
import { ScreenerService } from '../../api/screener.service';
import { UniversesService } from '../../api/universes.service';
import { WatchlistsService } from '../../api/watchlists.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { type JobHandle, JobsService } from '../../core/jobs/jobs.service';
import { formatDate, formatNumber } from '../../core/format/format';
import { ApiError, NEEDS_JOB_CODE, errorMessage } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { AddressWriter } from '../../core/router/url-state';
import { undoDelete } from '../../core/notify/undo';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { JobProgress, JobResult } from '../../shared/ui/job-progress';
import { PageHeader } from '../../shared/ui/page-header';
import { saveFile } from '../../shared/ui/export-button';
import { PermissionNote } from '../../shared/ui/permission-note';
import { type SegmentOption, Segmented } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { SaveUniverseSheet } from './save-universe-sheet';
import { FilterRanges, startingRules } from './filter-ranges';
import { screenCsv, screenFileName } from './screen-export';
import { ScreenAlerts } from './screen-alerts';
import { ScreenFilters } from './screen-filters';
import {
  ASSET_CLASSES,
  type AssetClass,
  type ScreenForm,
  emptyForm,
  NEEDS_PLAN,
  formatMetric,
  fromSpec,
  toSpec,
} from './screen-form';
import { presetDescription, presetName } from './screen-presets';
import { msg, t } from '../../core/i18n/translate';
import { DataUpdates } from '../../shared/ui/data-updates';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

const ORDER: SegmentOption<'desc' | 'asc'>[] = [
  { value: 'desc', label: msg('Highest first') },
  { value: 'asc', label: msg('Lowest first') },
];

/** A first read that has come back, with a value or an error. */
function answered(res: Resource<unknown>): boolean {
  return res.hasValue() || res.error() !== undefined;
}

/** The screen that is open: saved (with its id) or new. */
interface OpenScreen {
  id: string;
  name: string;
  /** The spec as saved, to tell whether the form changed since. */
  saved: string;
}

/**
 * The screener: filter instruments on price, fundamental and calendar
 * metrics, on the data as it was on a date, then keep the screen, or store it as a
 * universe for the lab.
 */
@Component({
  selector: 'app-screener-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    DataUpdates,
    TranslatePipe,
    RouterLink,
    PageHeader,
    PermissionNote,
    Segmented,
    DataTable,
    TableCell,
    LoadingState,
    ErrorState,
    EmptyState,
    SaveUniverseSheet,
    ScreenAlerts,
    JobProgress,
    ScreenFilters,
    HelpTip,
  ],
  templateUrl: './screener.page.html',
  styleUrl: './screener.page.scss',
})
export class ScreenerPage {
  private readonly api = inject(ScreenerService);
  private readonly universesApi = inject(UniversesService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly jobs = inject(JobsService);
  private readonly jobsApi = inject(JobsApiService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly coverage = inject(DataCoverageService);
  private readonly watchlistsApi = inject(WatchlistsService);
  private readonly doc = inject(DOCUMENT);

  private readonly sheet = viewChild.required(SaveUniverseSheet);
  // The alerts panel knows which saved screens alert (REQ-UNIV-SCR-26).
  private readonly alertsPanel = viewChild(ScreenAlerts);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  protected readonly assetClasses = ASSET_CLASSES;
  protected readonly order = ORDER;

  /** `?screen=`: the saved screen a link opens, once the form can show it. */
  readonly screen = input<string | undefined>();
  private linkedOpened: string | null = null;
  private readonly openLinked = effect(() => {
    const id = this.screen();
    if (!id || id === this.linkedOpened || !this.metrics.hasValue() || !this.screens.hasValue()) {
      return;
    }
    this.linkedOpened = id;
    const sort = this.sort();
    const found = this.screens.value().find((s) => s.id === id);
    untracked(() => {
      // The order in the link wins over the one the screen was saved with.
      if (found) void this.openScreen(found).then(() => this.sortBy(sort));
      else
        this.toasts.error(
          t('This is not there any more, or it belongs to someone else.'),
          t('No access'),
        );
    });
  });

  protected readonly metrics = resource({ loader: () => this.api.metrics() });
  protected readonly screens = resource({ loader: () => this.api.list() });
  /** Named starting screens (REQ-UNIV-SCR-21): first for someone with none saved. */
  protected readonly presets = resource({ loader: () => this.api.presets() });
  /**
   * Your screens and the presets have both answered, or failed. The builder
   * waits for this: a preset list that came later pushed it off a phone's
   * screen. A later reload never takes the builder away again.
   */
  protected readonly savedSettled = linkedSignal<boolean, boolean>({
    source: () => answered(this.screens) && answered(this.presets),
    computation: (now, before) => now || before?.value === true,
  });
  protected readonly presetName = presetName;
  protected readonly presetDescription = presetDescription;
  /** The preset the form was filled from, until the person opens or starts another. */
  protected readonly fromPreset = signal<string | null>(null);
  protected readonly universes = resource({ loader: () => this.universesApi.list() });
  /** Your watchlists, for adding matches in one action. Silent: the picker shows its own state. */
  protected readonly watchlists = resource({ loader: () => this.watchlistsApi.list(true) });

  protected readonly form = signal<ScreenForm>(emptyForm());

  /** `?sort=momentum_12_1.desc`: the order of the matches (REQ-UX-NAV-12). */
  readonly sort = input<string | undefined>();
  private readonly route = inject(ActivatedRoute);
  private readonly address = inject(AddressWriter);
  private sortRead = false;
  private readonly keepSort = effect(() => {
    const { sortBy, descending } = this.form();
    if (!this.metrics.hasValue()) return;
    if (!this.sortRead) {
      this.sortRead = true;
      // A linked screen fills the form first, and takes its order after that.
      if (untracked(this.screen)) return;
      const linked = untracked(this.sort);
      if (linked) untracked(() => this.sortBy(linked));
      return;
    }
    const now = sortBy ? `${sortBy}.${descending ? 'desc' : 'asc'}` : undefined;
    if (now !== (untracked(this.sort) || undefined)) {
      this.address.set(this.route, { sort: now ?? null });
    }
  });

  /** Take an order from a link; one that names no known figure changes nothing. */
  private sortBy(linked: string | undefined): void {
    const [, id, dir] = /^(.+)\.(asc|desc)$/.exec(linked ?? '') ?? [];
    if (!this.metricList().some((m) => m.id === id)) return;
    this.patch({ sortBy: id, descending: dir === 'desc' });
  }
  protected readonly asOf = signal('');
  protected readonly screenName = signal('');
  protected readonly open = signal<OpenScreen | null>(null);
  protected readonly tried = signal(false);
  protected readonly running = signal(false);
  protected readonly saving = signal(false);
  protected readonly result = signal<ScreenResult | null>(null);
  /** What the shown matches are sorted by, whatever the form says now. */
  protected readonly sortedBy = signal<string | null>(null);
  protected readonly savedUniverse = signal<ScreenUniverseView | null>(null);
  /** The size check of the last run: over the cap, or big enough for a job. */
  protected readonly size = signal<ScreenSize | null>(null);
  /** The background job of a large screen, while it runs and after. */
  protected readonly job = signal<JobHandle | null>(null);
  protected readonly jobRead = new JobResult<ScreenResult>();
  protected readonly cancelling = signal(false);
  /** Tickers picked in the matches, for Add to watchlist. */
  protected readonly picked = signal<ReadonlySet<string>>(new Set());
  protected readonly watchlistId = signal('');
  protected readonly adding = signal(false);
  private readonly clearPicks = effect(() => {
    this.result();
    untracked(() => this.picked.set(new Set()));
  });

  protected readonly canSave = computed(() => this.session.can('portfolio.manage'));
  protected readonly canUniverse = computed(() => this.session.can('lab.run'));

  protected readonly metricList = computed<MetricView[]>(() =>
    this.metrics.hasValue() ? this.metrics.value() : [],
  );
  /** No fundamentals stored: their metrics are greyed out, not offered. */
  protected readonly fundamentalsMissing = computed(
    () => this.coverage.has('fundamentals') === false,
  );
  protected readonly needsPlan = NEEDS_PLAN;
  protected readonly priceMetrics = computed(() =>
    this.metricList().filter((m) => m.group === 'price'),
  );
  protected readonly fundamentalMetrics = computed(() =>
    this.metricList().filter((m) => m.group === 'fundamental'),
  );
  protected readonly calendarMetrics = computed(() =>
    this.metricList().filter((m) => m.group === 'calendar'),
  );

  protected readonly checked = computed(() => toSpec(this.form(), this.metricList()));
  /** The range of each picked metric, next to its bounds (REQ-UNIV-SCR-20). */
  protected readonly ranges = new FilterRanges(() => ({
    spec: startingRules(this.checked().spec),
    asOf: this.asOf(),
    metrics: [
      ...new Set(
        this.form()
          .filters.map((f) => f.metric)
          .filter(Boolean),
      ),
    ],
  }));
  protected readonly errors = computed(() => (this.tried() ? this.checked().errors : []));
  /** The open screen is unchanged since it was saved or opened. */
  protected readonly unchanged = computed(() => {
    const o = this.open();
    return !!o && o.saved === JSON.stringify(this.checked().spec) && o.name === this.screenName();
  });

  protected readonly columns = computed<TableColumn<ScreenRow>[]>(() => {
    const r = this.result();
    const cols: TableColumn<ScreenRow>[] = [
      ...(this.canSave() ? [this.pickColumn] : []),
      { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
      { key: 'name', label: msg('Name'), wrap: true },
      { key: 'sector', label: msg('Sector'), mobile: 'hide' },
      {
        key: 'exchange',
        label: msg('Exchange'),
        value: (row) => exchangeLabel(row.exchange),
        mobile: 'hide',
      },
    ];
    for (const id of r?.metrics ?? []) {
      const m = this.metricList().find((x) => x.id === id);
      const unit = m?.unit ?? 'ratio';
      cols.push({
        key: `m:${id}`,
        label: t(m?.label ?? id),
        format: 'number',
        help: false,
        // On a phone card the sort metric sits beside the ticker, never in Details.
        ...(id === this.sortedBy() ? { mobile: 'figure' as const, hoist: 'never' as const } : {}),
        value: (row) => row.values[id] ?? null,
        display: (row) => formatMetric(row.values[id], unit, row.currency),
      });
    }
    return cols;
  });

  /** A checkbox per match, for Add to watchlist (REQ-UNIV-SCR-19). */
  private readonly pickColumn: TableColumn<ScreenRow> = {
    key: 'pick',
    label: msg('Pick'),
    sortable: false,
    searchable: false,
    help: false,
    mobile: 'inline',
    value: (row) => this.isPicked(row.ticker),
  };

  protected readonly rowKey = (r: ScreenRow) => r.ticker;
  protected readonly day = (v: string) => formatDate(v);

  /** Why a screen over the candidate cap did not run, and how to narrow it. */
  protected readonly capMessage = computed(() => {
    const z = this.size();
    if (!z?.over_cap) return '';
    return t(
      'This screen starts from {candidates} candidates, more than the limit of {max}. Narrow it: start from a universe, or pick asset classes, sectors, exchanges, a minimum price or a minimum dollar volume.',
      { candidates: formatNumber(z.candidates), max: formatNumber(z.max_candidates) },
    );
  });

  /**
   * Why nothing matched (REQ-UNIV-SCR-25): nothing fit the starting rules,
   * or the filter that removed the most candidates on its own.
   */
  protected readonly emptyReason = computed(() => {
    const r = this.result();
    if (!r || r.matched > 0) return '';
    if (r.candidates === 0) {
      return t(
        'Nothing fits the starting rules on this date. Widen the asset classes, sectors, exchanges, minimum price or minimum dollar volume, or start from another universe.',
      );
    }
    const top = (r.filter_drops ?? [])[0];
    if (!top || top.removed === 0) return t('Loosen a filter, or start from more instruments.');
    const label = this.metricList().find((m) => m.id === top.metric)?.label ?? top.metric;
    return t(
      'The filter on {metric} removes the most: {removed} of {candidates} candidates on its own. Loosen it first.',
      {
        metric: t(label),
        removed: formatNumber(top.removed),
        candidates: formatNumber(r.candidates),
      },
    );
  });

  /** Data older than it should be (REQ-UNIV-SCR-14), in the trader's words. */
  protected readonly staleNotes = computed(() => {
    const r = this.result();
    if (!r) return [];
    const out: string[] = [];
    const stale = r.stale ?? [];
    if (stale.includes('bars') && r.last_bar_date && r.last_session) {
      out.push(
        t(
          'The newest prices here are from {bar}, before the last closed session on {session}. Update prices to see current values.',
          { bar: formatDate(r.last_bar_date), session: formatDate(r.last_session) },
        ),
      );
    }
    if (stale.includes('statements') && r.last_statement_date) {
      out.push(
        t(
          'The newest company figures here are for the period that ended {date}. Newer ones may be missing.',
          { date: formatDate(r.last_statement_date) },
        ),
      );
    }
    return out;
  });

  /** "Prices to 31 Dec 2024. Company figures to 30 Sep 2024." */
  protected readonly freshness = computed(() => {
    const r = this.result();
    if (!r) return '';
    const parts: string[] = [];
    if (r.last_bar_date) parts.push(t('Prices to {date}.', { date: formatDate(r.last_bar_date) }));
    if (r.last_statement_date) {
      parts.push(t('Company figures to {date}.', { date: formatDate(r.last_statement_date) }));
    }
    return parts.join(' ');
  });

  protected readonly jobNote = computed(() => {
    const z = this.size();
    return z?.use_job
      ? t('A large screen: {n} candidates. It runs in the background.', {
          n: formatNumber(z.candidates),
        })
      : '';
  });

  protected readonly resultSummary = computed(() => {
    const r = this.result();
    if (!r) return '';
    const matched =
      r.matched === 1 ? t('1 match') : t('{n} matches', { n: formatNumber(r.matched) });
    return t('{matched} out of {candidates}, on {date}.', {
      matched,
      candidates: formatNumber(r.candidates),
      date: formatDate(r.as_of),
    });
  });

  /** "2 saved screens. The last run found 37 matches out of 4,812." */
  protected readonly standfirst = computed(() => {
    const r = this.result();
    if (r) {
      const matched =
        r.matched === 1 ? t('1 match') : t('{n} matches', { n: formatNumber(r.matched) });
      return t('The last run found {matched} out of {candidates} on {date}.', {
        matched,
        candidates: formatNumber(r.candidates),
        date: formatDate(r.as_of),
      });
    }
    const n = this.screens.hasValue() ? this.screens.value().length : 0;
    const lead = n
      ? `${n === 1 ? t('{n} saved screen.', { n }) : t('{n} saved screens.', { n })} `
      : '';
    return `${lead}${t('Filter on price and company numbers as they were on any date.')}`;
  });

  // ---- the form ---------------------------------------------------------------------

  protected patch(change: Partial<ScreenForm>): void {
    this.form.update((f) => ({ ...f, ...change }));
  }

  protected toggleClass(value: AssetClass, on: boolean): void {
    const now = this.form().assetClasses.filter((c) => c !== value);
    this.patch({ assetClasses: on ? [...now, value] : now });
  }

  protected toggleColumn(id: string, on: boolean): void {
    const now = this.form().columns.filter((c) => c !== id);
    this.patch({ columns: on ? [...now, id] : now });
  }

  protected startOver(): void {
    this.form.set(emptyForm());
    this.open.set(null);
    this.fromPreset.set(null);
    this.screenName.set('');
    this.tried.set(false);
    this.result.set(null);
    this.savedUniverse.set(null);
    this.size.set(null);
  }

  // ---- run -------------------------------------------------------------------------

  /**
   * Check the size first. Over the cap nothing runs and the page says how
   * to narrow the screen. Above the job threshold the screen runs as a
   * background job with progress. Otherwise it runs directly.
   */
  /** Counts the runs: an answer that comes after a newer run started is dropped. */
  private latest = 0;

  async run(): Promise<void> {
    this.tried.set(true);
    const { spec, errors } = this.checked();
    if (errors.length) return;
    const body: ScreenRunRequest = { spec, as_of: this.asOf() || null };
    const mine = ++this.latest;
    this.running.set(true);
    this.job()?.stop();
    this.job.set(null);
    this.jobRead.reset();
    try {
      await this.runSized(body, mine);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      if (mine === this.latest) this.running.set(false);
    }
    if (mine !== this.latest) return;
    if (this.result() || this.capMessage() || this.job()) this.showMatches();
  }

  /**
   * Below desktop the matches sit under the long builder. After a run, bring
   * them into view so the answer is not off screen.
   */
  private showMatches(): void {
    if (typeof window === 'undefined' || window.matchMedia?.('(min-width: 1100px)').matches) return;
    const el = this.host.nativeElement.querySelector<HTMLElement>('.results');
    el?.scrollIntoView?.({ block: 'start' });
  }

  private async runSized(body: ScreenRunRequest, mine: number): Promise<void> {
    this.sortedBy.set(body.spec?.sort_by ?? null);
    try {
      const size = await this.api.size(body);
      if (mine !== this.latest) return;
      this.size.set(size);
      if (size.over_cap) {
        this.result.set(null);
      } else if (size.use_job) {
        await this.runAsJob(body, mine);
      } else {
        const result = await this.api.run(body);
        if (mine === this.latest) this.show(body, result);
      }
    } catch (err) {
      // Few candidates, but slow to answer: the same screen as a job.
      if (!(err instanceof ApiError) || err.code !== NEEDS_JOB_CODE) throw err;
      if (mine === this.latest) await this.runAsJob(body, mine);
    }
  }

  private show(body: ScreenRunRequest, result: ScreenResult): void {
    this.result.set(result);
    this.ranges.fromRun({ spec: startingRules(body.spec ?? {}), asOf: body.as_of ?? '' }, result);
  }

  private async runAsJob(body: ScreenRunRequest, mine: number): Promise<void> {
    this.result.set(null);
    const queued = await this.api.submitJob(body);
    if (mine !== this.latest) return;
    const handle = this.jobs.track(queued.id, this.destroyRef);
    this.job.set(handle);
    this.showMatches();
    const last = await handle.finished;
    if (last?.status !== 'succeeded' || mine !== this.latest) return;
    const result = await this.jobRead.load(() => this.api.jobResult(queued.id));
    if (result && mine === this.latest) this.show(body, result);
  }

  protected async cancelJob(handle: JobHandle): Promise<void> {
    this.cancelling.set(true);
    try {
      await this.jobsApi.cancel(handle.jobId);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.cancelling.set(false);
    }
  }

  // ---- matches: pick, export, add to a watchlist -----------------------------------------

  protected isPicked(ticker: string): boolean {
    return this.picked().has(ticker);
  }

  protected pick(ticker: string, on: boolean): void {
    const next = new Set(this.picked());
    if (on) next.add(ticker);
    else next.delete(ticker);
    this.picked.set(next);
  }

  /** Save the matches with every shown column as CSV, formula cells escaped. */
  protected download(): void {
    const r = this.result();
    if (!r) return;
    const blob = new Blob([screenCsv(r, this.metricList())], { type: 'text/csv;charset=utf-8' });
    saveFile(this.doc, { blob, filename: screenFileName(this.screenName(), r.as_of) });
  }

  /** Add the picked matches, or all of them, to the chosen watchlist in one call. */
  protected async addToWatchlist(all: boolean): Promise<void> {
    const r = this.result();
    const id = this.watchlistId();
    if (!r || !id) return;
    const tickers = all ? r.rows.map((row) => row.ticker) : [...this.picked()];
    if (!tickers.length) return;
    this.adding.set(true);
    try {
      const out = await this.watchlistsApi.addTickers(id, { tickers });
      const name = out.watchlist.name;
      this.toasts.success(
        out.added === 0
          ? t('{name} already holds them all.', { name })
          : out.added === 1
            ? t('Added 1 name to {name}.', { name })
            : t('Added {n} names to {name}.', { n: formatNumber(out.added), name }),
      );
      if (!all) this.picked.set(new Set());
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.adding.set(false);
    }
  }

  // ---- saved screens ------------------------------------------------------------------

  async openScreen(s: SavedScreenView): Promise<void> {
    // The form reads percent bounds through the metric units: wait for them.
    if (!this.metrics.hasValue()) return;
    try {
      const fresh = await this.api.get(s.id);
      this.load(fresh);
      this.result.set(null);
      this.savedUniverse.set(null);
    } catch (err) {
      // A read: the error interceptor does not toast it, so say so here.
      this.toasts.error(errorMessage(err), t('Could not open {name}', { name: s.name }));
      return;
    }
    await this.runOpened();
  }

  /**
   * A screen or preset someone chose runs at once, and the keyboard goes to
   * its matches: Run screen is dozens of tab stops further on
   * (REQ-UNIV-SCR-27). Focus stays put when they moved on meanwhile.
   */
  private async runOpened(): Promise<void> {
    const from = this.doc.activeElement;
    await this.run();
    if (!this.result() && !this.capMessage()) return;
    const now = this.doc.activeElement;
    if (now !== from && now !== this.doc.body) return;
    if (from && !from.closest?.('.saved')) return;
    this.host.nativeElement.querySelector<HTMLElement>('#results-title')?.focus();
  }

  /**
   * Fill the form from a preset as a new screen and run it: change it, or
   * name it and save it as your own. Nothing is saved until then.
   */
  async openPreset(p: ScreenPresetView): Promise<void> {
    if (!this.metrics.hasValue()) return;
    this.form.set(fromSpec(p.spec, this.metricList()));
    this.open.set(null);
    this.fromPreset.set(p.id);
    this.screenName.set(this.presetName(p));
    this.tried.set(false);
    this.result.set(null);
    this.savedUniverse.set(null);
    this.size.set(null);
    this.toasts.info(
      t('Opened the {name} preset. Change it, or save it as your own.', {
        name: this.presetName(p),
      }),
    );
    await this.runOpened();
  }

  private load(s: SavedScreenView): void {
    const form = fromSpec(s.spec, this.metricList());
    this.form.set(form);
    this.fromPreset.set(null);
    this.screenName.set(s.name);
    this.tried.set(false);
    // Compare against the spec as this form would send it.
    const spec = toSpec(form, this.metricList()).spec;
    this.open.set({ id: s.id, name: s.name, saved: JSON.stringify(spec) });
  }

  /** Save changes to the open screen, or save a new one. */
  async save(asNew = false): Promise<void> {
    this.tried.set(true);
    const { spec, errors } = this.checked();
    const name = this.screenName().trim();
    if (errors.length) return;
    if (!name) {
      this.toasts.info(t('Name the screen first.'));
      return;
    }
    const open = asNew ? null : this.open();
    this.saving.set(true);
    try {
      const saved = open
        ? await this.api.update(open.id, { name, spec })
        : await this.api.create({ name, spec });
      this.load(saved);
      this.screens.reload();
      this.toasts.success(
        open
          ? t('Saved the changes to {name}.', { name: saved.name })
          : t('Saved {name}.', { name: saved.name }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.saving.set(false);
    }
  }

  async remove(s: SavedScreenView): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Delete {name}?', { name: s.name }),
      message: this.alertsPanel()?.hasAlert(s.id)
        ? t(
            'The screen and its alert go, with the names the alert found. Universes made from it stay. You can undo it right after.',
          )
        : t('The screen goes. Universes made from it stay. You can undo it right after.'),
      confirmLabel: t('Delete screen'),
      tone: 'danger',
    });
    if (!ok) return;
    try {
      await this.api.delete(s.id);
      if (this.open()?.id === s.id) this.open.set(null);
      this.screens.reload();
      this.toasts.success(
        t('Deleted {name}.', { name: s.name }),
        undefined,
        undoDelete(
          this.toasts,
          s.name,
          () => this.api.restore(s.id),
          () => {
            this.screens.reload();
            this.alertsPanel()?.reload();
          },
        ),
      );
    } catch {
      // The error interceptor already showed the API's message.
    }
  }

  // ---- universe ----------------------------------------------------------------------

  async saveAsUniverse(): Promise<void> {
    this.tried.set(true);
    const { spec, errors } = this.checked();
    if (errors.length) return;
    const open = this.open();
    const screenId = open && this.unchanged() ? open.id : null;
    const saved = await this.sheet().open(
      spec as ScreenSpec,
      screenId,
      this.screenName() || t('My screen'),
    );
    if (!saved) return;
    this.savedUniverse.set(saved);
    this.toasts.success(
      t('Saved the universe {name}. Its members appear when the refresh ends.', {
        name: saved.universe.name ?? saved.universe.id,
      }),
    );
  }
}
