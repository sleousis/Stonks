import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  resource,
  signal,
  untracked,
} from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import type {
  EnsureDataRequest,
  EnsureReport,
  MembersInYear,
  MembershipSpanView,
  UniverseRefreshView,
  UniverseUser,
  UniverseView,
} from '../../api/models';
import { UniversesService } from '../../api/universes.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { type JobHandle, JobsService } from '../../core/jobs/jobs.service';
import {
  formatDate,
  formatNumber,
  formatPercent,
  isoDay,
  zoneName,
} from '../../core/format/format';
import { ApiError } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { DateTimePipe, NumPipe } from '../../shared/format.pipes';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { ExportButton } from '../../shared/ui/export-button';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { JobProgress, JobResult } from '../../shared/ui/job-progress';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { sourceLabel } from '../data/data-labels';
import { UniverseEditor } from './universe-editor';
import { KIND_LABEL, isStale } from './universe-form';
import { msg, t } from '../../core/i18n/translate';
import { DataUpdates } from '../../shared/ui/data-updates';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

type EnsureSource = '' | NonNullable<EnsureDataRequest['source']>;
const SOURCES: readonly { value: EnsureSource; label: string }[] = [
  { value: '', label: msg('Default source') },
  ...(['eodhd', 'yahoo', 'defillama'] as const).map((value) => ({
    value,
    label: sourceLabel(value),
  })),
];

const INTERVALS = ['1d', '1w', '1h', '4h', '30m', '15m', '5m', '1m'] as const;
/** Members per page: thousands of tickers never render at once. */
export const MEMBERS_PAGE_SIZE = 50;
/** Membership history rows per request. Show more asks for the next page. */
export const HISTORY_PAGE_SIZE = 50;

interface MemberRow {
  ticker: string;
}

/**
 * One universe: members on a date (a paged table with a finder), the
 * membership history (who joined and left, when), Edit (the same form as
 * a new universe), refresh (definition to membership rows) and Fetch
 * missing data (only the missing bars), both background jobs followed to
 * completion with their result reads retryable, and delete with a typed
 * confirm.
 */
@Component({
  selector: 'app-universe-detail-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    ExportButton,
    DataUpdates,
    TranslatePipe,
    PageHeader,
    JobProgress,
    LoadingState,
    EmptyState,
    ErrorState,
    RouterLink,
    DateTimePipe,
    NumPipe,
    PermissionNote,
    DataTable,
    UniverseEditor,
  ],
  templateUrl: './universe-detail.page.html',
  styleUrl: './universe-detail.page.scss',
})
export class UniverseDetailPage {
  private readonly api = inject(UniversesService);
  private readonly jobs = inject(JobsService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);
  private readonly session = inject(SessionService);

  /** Refresh and Ensure data are lab work; delete breaks strategies, so admins only. */
  protected readonly canRefresh = computed(() => this.session.can('lab.run'));
  protected readonly canDelete = computed(() => this.session.can('universe.admin'));
  /** Admins see the Advanced parts: the definition as JSON and the data source. */
  protected readonly isAdmin = computed(() => this.session.can('operations.run'));

  readonly id = input.required<string>();
  /** `?fill=1`: a list just created fills its members at once, without asking. */
  readonly fill = input<string>();
  private filled = false;

  protected readonly universe = resource({
    params: () => ({ id: this.id() }),
    loader: ({ params }) => this.api.get(params.id),
  });

  /** The id names no stored universe (deleted, or a bad link). */
  protected readonly missing = computed(() => {
    const err = this.universe.error();
    return err instanceof ApiError && err.status === 404;
  });

  protected readonly asOf = signal(isoDay());
  protected readonly members = resource({
    params: () => ({ id: this.id(), asOf: this.asOf() }),
    loader: ({ params }) => this.api.members(params.id, params.asOf),
  });

  /** Times on this page are in the person's zone, named once (REQ-UNIV-XC-12). */
  protected readonly zone = zoneName();

  // ---- members per year (REQ-UNIV-SET-20) ---------------------------------
  protected readonly coverage = resource({
    params: () => ({ id: this.id() }),
    loader: ({ params }) => this.api.coverage(params.id),
  });
  /** Newest year first: the thin years are the old ones at the end. */
  protected readonly coverageRows = computed<MembersInYear[]>(() =>
    this.coverage.hasValue() ? [...(this.coverage.value().years ?? [])].reverse() : [],
  );
  protected readonly coverageColumns: TableColumn<MembersInYear>[] = [
    { key: 'year', label: msg('Year'), mobile: 'title', display: (y) => String(y.year) },
    { key: 'as_of', label: msg('Counted on'), display: (y) => formatDate(y.as_of) },
    { key: 'members', label: msg('Members'), format: 'integer', mobile: 'figure' },
    {
      key: 'share',
      label: msg('Of today'),
      value: (y) => y.share ?? null,
      display: (y) =>
        y.share == null
          ? '–'
          : y.thin
            ? t('{share}, thin', { share: formatPercent(y.share, { digits: 0 }) })
            : formatPercent(y.share, { digits: 0 }),
      mobile: 'inline',
    },
  ];
  protected readonly coverageKey = (y: MembersInYear) => String(y.year);

  /**
   * "480 on 10 Mar 2026". A date the server picked (no date asked) is the
   * UTC date, and says so (REQ-UNIV-SET-14).
   */
  protected readonly membersLine = computed(() => {
    if (!this.members.hasValue()) return '';
    const m = this.members.value();
    const values = { n: formatNumber(m.count, { digits: 0 }), date: formatDate(m.as_of) };
    return m.as_of_default ? t('{n} on {date}, today in UTC', values) : t('{n} on {date}', values);
  });

  /** Narrows the member table to tickers containing this text. */
  protected readonly find = signal('');
  protected readonly memberRows = computed<MemberRow[]>(() => {
    if (!this.members.hasValue()) return [];
    const needle = this.find().trim().toUpperCase();
    const tickers = this.members.value().tickers;
    return (needle ? tickers.filter((t) => t.toUpperCase().includes(needle)) : tickers).map(
      (ticker) => ({ ticker }),
    );
  });
  protected readonly memberColumns: TableColumn<MemberRow>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
  ];
  protected readonly memberKey = (m: MemberRow) => m.ticker;
  protected readonly membersPageSize = MEMBERS_PAGE_SIZE;
  protected readonly day = formatDate;

  protected readonly kindLabel = KIND_LABEL;
  protected readonly sources = SOURCES;
  protected readonly intervals = INTERVALS;
  /** The universe's name, else its id. */
  protected readonly name = computed(
    () => (this.universe.hasValue() && this.universe.value().name) || this.id(),
  );
  protected readonly specJson = computed(() =>
    this.universe.hasValue() ? JSON.stringify(this.universe.value().spec, null, 2) : '',
  );

  constructor() {
    effect(() => {
      if (this.fill() !== '1' || !this.universe.hasValue() || this.filled) return;
      this.filled = true;
      untracked(() => void this.refresh(false));
    });
  }

  /** The definition changed after the last refresh. */
  protected readonly stale = computed(
    () => this.universe.hasValue() && isStale(this.universe.value()),
  );

  /** The description, else "A rule universe with 480 members, refreshed 2026-10-10." */
  protected readonly standfirst = computed(() => {
    if (!this.universe.hasValue()) return null;
    const u = this.universe.value();
    if (u.description) return u.description;
    const kind = t(KIND_LABEL[u.kind]).toLowerCase();
    const an = /^[aeiou]/.test(KIND_LABEL[u.kind].toLowerCase());
    if (u.member_count == null || !u.refreshed_at) {
      return an
        ? t('An {kind} universe, not filled yet. Refresh it to build its members.', { kind })
        : t('A {kind} universe, not filled yet. Refresh it to build its members.', { kind });
    }
    const n = formatNumber(u.member_count, { digits: 0 });
    const members = u.member_count === 1 ? t('{n} member', { n }) : t('{n} members', { n });
    const values = { kind, members, date: formatDate(u.refreshed_at) };
    return an
      ? t('An {kind} universe with {members}, refreshed {date}.', values)
      : t('A {kind} universe with {members}, refreshed {date}.', values);
  });

  // ---- membership history -------------------------------------------------
  /** Tickers containing this text, applied on Enter or when the field loses focus. */
  protected readonly historyFind = signal('');
  protected readonly historyLimit = signal(HISTORY_PAGE_SIZE);
  protected readonly history = resource({
    params: () => ({ id: this.id(), ticker: this.historyFind(), limit: this.historyLimit() }),
    loader: ({ params }) =>
      this.api.history(params.id, { ticker: params.ticker.trim(), limit: params.limit }),
  });
  protected readonly historyColumns: TableColumn<MembershipSpanView>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
    {
      key: 'start_date',
      label: msg('Joined'),
      // Open ends sort first (joined) or last (left), and read as words.
      value: (s) => s.start_date ?? '0000-00-00',
      display: (s) => (s.start_date ? formatDate(s.start_date) : t('From the start')),
    },
    {
      key: 'end_date',
      label: msg('Left on'),
      value: (s) => s.end_date ?? '9999-99-99',
      display: (s) => (s.end_date ? formatDate(s.end_date) : t('Still a member')),
    },
  ];
  protected readonly historyKey = (s: MembershipSpanView) => `${s.ticker}:${s.start_date ?? ''}`;

  protected findInHistory(text: string): void {
    this.historyLimit.set(HISTORY_PAGE_SIZE);
    this.historyFind.set(text);
  }

  protected moreHistory(): void {
    this.historyLimit.update((n) => n + HISTORY_PAGE_SIZE);
  }

  // ---- edit ---------------------------------------------------------------
  protected readonly editing = signal(false);
  /** Stored universes a rule may start from, read when the form opens. */
  protected readonly allUniverses = resource({
    params: () => (this.editing() ? {} : undefined),
    loader: () => this.api.list(),
  });

  /** A list rebuilds its members on save; other kinds wait for a Refresh. */
  protected edited(u: UniverseView): void {
    this.editing.set(false);
    this.universe.set(u);
    if (u.kind === 'list') {
      this.toasts.success(t('Saved {name}. Rebuilding its members now.', { name: u.name || u.id }));
      void this.refresh(false);
    } else {
      this.toasts.success(
        t('Saved {name}. Refresh it to rebuild the members.', { name: u.name || u.id }),
      );
    }
  }

  // ---- refresh ------------------------------------------------------------
  protected readonly refreshRun = signal<JobHandle | null>(null);
  /** The refresh's counts; a failed read offers Try again. */
  protected readonly refreshResult = new JobResult<UniverseRefreshView>();
  protected readonly refreshing = signal(false);

  /** `ask` false: a list saved just now, where the refresh is part of the save. */
  async refresh(ask = true): Promise<void> {
    if (this.refreshing() || !this.canRefresh()) return;
    const id = this.id();
    const ok =
      !ask ||
      (await this.confirm.confirm({
        title: t('Refresh {name}?', { name: this.name() }),
        message: t(
          'Rebuilds the membership from the definition. Running it twice changes nothing. Lab runs and trading runs use the new members.',
        ),
        confirmLabel: t('Refresh'),
      }));
    if (!ok) return;
    this.refreshing.set(true);
    this.refreshResult.reset();
    try {
      const job = await this.api.refresh(id);
      this.refreshRun()?.stop();
      const handle = this.jobs.track(job.id, this.destroyRef);
      this.refreshRun.set(handle);
      const last = await handle.finished;
      // A failed refresh too: the page then says why, and since when the
      // members stand (REQ-UNIV-SET-25).
      this.universe.reload();
      if (last?.status === 'succeeded') {
        this.members.reload();
        this.history.reload();
        this.coverage.reload();
        const result = await this.refreshResult.load(() => this.api.refreshResult(job.id));
        if (result) {
          this.toasts.success(
            t('Refreshed {name}: {n} members today.', {
              name: this.name(),
              n: result.current_members,
            }),
          );
        }
      }
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.refreshing.set(false);
    }
  }

  // ---- ensure data --------------------------------------------------------
  protected readonly start = signal(isoDay(new Date(Date.now() - 365 * 86_400_000)));
  protected readonly end = signal(isoDay());
  protected readonly interval = signal('1d');
  protected readonly source = signal<'' | NonNullable<EnsureDataRequest['source']>>('');
  protected readonly ensureSubmitted = signal(false);
  protected readonly windowError = computed(() =>
    this.start() && this.end() && this.start() <= this.end()
      ? null
      : t('The start date must be on or before the end date.'),
  );
  protected readonly ensureRun = signal<JobHandle | null>(null);
  /** What the fetch did; a failed read offers Try again. */
  protected readonly ensureResult = new JobResult<EnsureReport>();
  protected readonly ensuring = signal(false);

  async ensure(): Promise<void> {
    this.ensureSubmitted.set(true);
    if (!this.canRefresh() || this.windowError() || this.ensuring()) return;
    const id = this.id();
    const body: EnsureDataRequest = {
      start: this.start(),
      end: this.end(),
      interval: this.interval(),
      source: this.source() || null,
    };
    const ok = await this.confirm.confirm({
      title: t('Fetch missing data for {name}?', { name: this.name() }),
      message: t(
        'Fetches only the {interval} prices our data is missing for the members from {start} to {end}. Paid data plans may charge per call.',
        { interval: body.interval ?? '', start: formatDate(body.start), end: formatDate(body.end) },
      ),
      confirmLabel: t('Fetch missing data'),
    });
    if (!ok) return;
    this.ensuring.set(true);
    this.ensureResult.reset();
    try {
      const job = await this.api.ensure(id, body);
      this.ensureRun()?.stop();
      const handle = this.jobs.track(job.id, this.destroyRef);
      this.ensureRun.set(handle);
      const last = await handle.finished;
      if (last?.status === 'succeeded') {
        const report = await this.ensureResult.load(() => this.api.ensureResult(job.id));
        if (report) {
          this.toasts.success(
            report.tickers_fetched === 1
              ? t('Fetched 1 ticker, {current} already up to date.', {
                  current: report.tickers_up_to_date ?? 0,
                })
              : t('Fetched {n} tickers, {current} already up to date.', {
                  n: report.tickers_fetched ?? 0,
                  current: report.tickers_up_to_date ?? 0,
                }),
          );
        }
      }
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.ensuring.set(false);
    }
  }

  // ---- sharing (Owner UNIV1) ---------------------------------------------
  /** The owner or an admin flips the one "shared with everyone" switch. */
  protected readonly canShare = computed(
    () =>
      this.canRefresh() &&
      this.universe.hasValue() &&
      (this.universe.value().mine || this.isAdmin()),
  );
  protected readonly sharing = signal(false);
  /** A running strategy, a subscription or the trading run opens it to everyone. */
  protected readonly openToAll = computed(
    () => this.universe.hasValue() && !!this.universe.value().open_to_all,
  );

  async toggleShared(shared: boolean): Promise<void> {
    this.sharing.set(true);
    try {
      await this.api.share(this.id(), shared);
      this.toasts.success(
        shared
          ? t('Shared with everyone, read only.')
          : this.openToAll()
            ? t('No longer shared. Everyone can still read it while something running uses it.')
            : t('Private again: only you and admins see it.'),
      );
      this.universe.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.sharing.set(false);
    }
  }

  // ---- delete -------------------------------------------------------------
  protected readonly deleting = signal(false);
  /** What a refused delete (409) says still uses the universe (REQ-UNIV-SET-24). */
  protected readonly usedBy = signal<readonly UniverseUser[]>([]);

  /** "Strategy mom_1 (on trial)": one user of the universe in words. */
  protected userLabel(u: UniverseUser): string {
    const name = u.name || u.id || '';
    switch (u.kind) {
      case 'production':
        return t('The daily trading run');
      case 'breadth':
        return t('The market breadth card');
      case 'strategy':
        return t('Strategy {name}', { name });
      case 'universe':
        return t('Rule universe {name}', { name });
      default:
        return u.id
          ? t('Your screen alert {name}', { name })
          : t('A screen alert of another person');
    }
  }

  async remove(): Promise<void> {
    if (!this.canDelete()) return;
    const id = this.id();
    const ok = await this.confirm.confirm({
      title: t('Delete {name}?', { name: this.name() }),
      message: t(
        'Removes the definition and its members for good. It is refused while a strategy, another universe, a screen alert or the trading run uses it.',
      ),
      confirmLabel: t('Delete universe'),
      tone: 'danger',
      typedConfirmation: id,
    });
    if (!ok) return;
    this.deleting.set(true);
    this.usedBy.set([]);
    try {
      await this.api.delete(id);
      this.toasts.success(t('Deleted {name}.', { name: this.name() }));
      await this.router.navigate(['/universes']);
    } catch (err) {
      // The error interceptor already showed the API's message. What uses the
      // universe stays on the page, so each can be changed in turn.
      if (err instanceof ApiError && err.code === 'universe_in_use') {
        this.usedBy.set((err.problem['used_by'] as UniverseUser[] | undefined) ?? []);
      }
    } finally {
      this.deleting.set(false);
    }
  }
}
