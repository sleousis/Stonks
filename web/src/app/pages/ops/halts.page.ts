import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
  signal,
  viewChild,
} from '@angular/core';

import { HaltsService } from '../../api/halts.service';
import { UsersService } from '../../api/users.service';
import type { HaltView, KillSwitchRequest } from '../../api/models';
import type { Permission } from '../../core/auth/permissions';
import { SessionService } from '../../core/auth/session.service';
import { formatDateTime, parseInstant } from '../../core/format/format';
import { BROKER_RUNBOOK_URL } from '../../core/halts/broker-runbook';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { KillResumeService } from '../../core/halts/kill-resume.service';
import { StopTradingService } from '../../core/halts/stop-trading.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { HelpTip } from '../../shared/ui/help-tip';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { NoBook, bookState } from '../../shared/ui/no-book';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { DataHoldsPanel } from '../data/data-holds-panel';
import { HaltCancels } from './halt-cancels';
import { HALT_KIND_LABEL, HALT_STOPS_LABEL, haltAction } from './halt-labels';
import { ResumeSheet } from './resume-sheet';
import { ControlsReviewCard } from './controls-review-card';
import { StrategyStopsPanel } from './strategy-stops-panel';

type KillScope = KillSwitchRequest['scope'];

/**
 * Who started or ended a halt, in words: "You", the person's name, or
 * "Automatic" for a rule, a check or the server. Never an id (AO-17).
 */
export function actorText(
  actor: string | null | undefined,
  meId: string | null,
  names: ReadonlyMap<string, string> = new Map(),
): string {
  const raw = (actor ?? '').trim();
  const person = raw.startsWith('user:') || raw.startsWith('usr_');
  if (!person) return t('Automatic');
  const id = raw.replace(/^user:/, '');
  if (id === meId) return t('You');
  return names.get(id) ?? t('Another person');
}

/** "You, 10 Oct 15:39": who started a halt and when. */
export function startedText(h: HaltView, meId: string | null, names?: ReadonlyMap<string, string>) {
  return `${actorText(h.tripped_by, meId, names)}, ${formatDateTime(h.tripped_at)}`;
}

/** "Automatic, 20 Sep 10:00" or "Expired, ...": who ended a halt and when. */
export function endedText(h: HaltView, meId: string | null, names?: ReadonlyMap<string, string>) {
  const expired = !h.cleared_by || (h.cleared_by === 'system' && h.clear_reason === 'expired');
  const who = expired ? t('Expired') : actorText(h.cleared_by, meId, names);
  return h.cleared_at ? `${who}, ${formatDateTime(h.cleared_at)}` : who;
}

/** How long a past halt held, in milliseconds; null while it holds. */
export function haltMs(h: Pick<HaltView, 'tripped_at' | 'cleared_at'>): number | null {
  const start = parseInstant(h.tripped_at);
  const end = parseInstant(h.cleared_at);
  return start && end ? Math.max(0, end.getTime() - start.getTime()) : null;
}

export type HaltSort = 'newest' | 'oldest' | 'kind' | 'scope' | 'stops';

export const HALT_SORTS: readonly { value: HaltSort; label: string }[] = [
  { value: 'newest', label: msg('Newest first') },
  { value: 'oldest', label: msg('Oldest first') },
  { value: 'kind', label: msg('Kind') },
  { value: 'scope', label: msg('Scope') },
  { value: 'stops', label: msg('What it stops') },
];

/** Orders halts the way the old sortable table could (old halts table, initialSort tripped_at desc). */
export function sortHalts<H extends Pick<HaltView, 'kind' | 'halt' | 'tripped_at'>>(
  rows: readonly H[],
  by: HaltSort,
  scope: (h: H) => string,
): H[] {
  const newest = (a: H, b: H) => Date.parse(b.tripped_at) - Date.parse(a.tripped_at);
  const text = (f: (h: H) => string) => (a: H, b: H) => f(a).localeCompare(f(b)) || newest(a, b);
  const cmp: Record<HaltSort, (a: H, b: H) => number> = {
    newest,
    oldest: (a, b) => -newest(a, b),
    kind: text((h) => HALT_KIND_LABEL[h.kind] ?? h.kind),
    scope: text(scope),
    stops: text((h) => HALT_STOPS_LABEL[h.halt] ?? h.halt),
  };
  return [...rows].sort(cmp[by]);
}

/**
 * Halts stop new orders before they reach the broker. Shows the active
 * ones with their way out (resume a kill switch, clear the others), opens
 * the one Stop trading sheet (M7: the same sheet as the session strip, on
 * the portfolio on screen, with a ticket and a reason), and lists past
 * halts. Resuming confirms as a ticket with the PAPER or LIVE stamp
 * (UX-51). The page refreshes itself and follows the app-wide halt state
 * (UX-45).
 */
@Component({
  selector: 'app-halts-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    DataHoldsPanel,
    HaltCancels,
    GuardedSection,
    ModeStamp,
    PageHeader,
    DataTable,
    StatusPill,
    LoadingState,
    ErrorState,
    PermissionNote,
    HelpTip,
    UpdatedAgo,
    ResumeSheet,
    StrategyStopsPanel,
    ControlsReviewCard,
    NoBook,
    TranslatePipe,
  ],
  templateUrl: './halts.page.html',
  styleUrl: './halts.page.scss',
})
export class HaltsPage {
  private readonly api = inject(HaltsService);
  private readonly state = inject(HaltStateService);
  private readonly stopTrading = inject(StopTradingService);
  private readonly toasts = inject(ToastService);
  private readonly resumer = inject(KillResumeService);
  private readonly resumeSheet = viewChild.required(ResumeSheet);
  protected readonly session = inject(SessionService);
  private readonly portfolios = inject(PortfolioContextService);
  private readonly users = inject(UsersService);
  /**
   * Portfolio > Stop and resume for everyone; System > Halts (`scope: 'all'`)
   * is the same page for admins, named for every scope (F33).
   */
  readonly scope = input<string | undefined>();
  private readonly allScopes = computed(() => this.scope() === 'all');
  /**
   * A first-time user with no portfolio (REQ-PORT-UX-14): what shows here
   * and one action to open a paper portfolio. System > Halts never asks.
   */
  protected readonly noBook = computed(
    () => !this.allScopes() && bookState(this.portfolios) === 'none',
  );
  protected readonly title = computed(() => (this.allScopes() ? t('Halts') : t('Stop and resume')));

  /** Turning the kill switch on (one portfolio). */
  protected readonly canKill = computed(() => this.session.can('killswitch.user'));
  /** The caller's portfolios. */
  protected readonly portfolioOptions = this.portfolios.options;
  /** Real money somewhere in the caller's portfolios: the kill button wears the brass ring. */
  protected readonly anyLive = computed(() =>
    this.portfolioOptions().some((p) => p.trading === 'live'),
  );

  /**
   * The app-wide halt state could not be read (a failed read, or offline):
   * "Halt state unknown" with the last good read, never a clear state
   * (REQ-PORT-UX-12).
   */
  protected readonly unknown = computed(() => {
    if (this.state.status() !== 'unknown') return null;
    const at = this.state.readAt();
    return at === null
      ? t('Halt state unknown.')
      : t('Halt state unknown. Last read {time}.', {
          time: formatDateTime(new Date(at).toISOString()),
        });
  });

  /** Every halt, cleared ones included; split into active and past below. */
  protected readonly halts = resource({ loader: () => this.api.list(true) });
  /**
   * How the active halts are ordered. Newest first by default, as the old
   * table's initial sort, and by kind, scope or what they stop on demand.
   */
  protected readonly activeSort = signal<HaltSort>('newest');
  protected readonly sortOptions = HALT_SORTS;
  protected readonly active = computed(() => {
    const rows = this.halts.hasValue() ? this.halts.value().filter((h) => h.active) : [];
    return sortHalts(rows, this.activeSort(), (h) => this.scopeText(h));
  });
  protected readonly past = computed(() =>
    this.halts.hasValue() ? this.halts.value().filter((h) => !h.active) : [],
  );

  /**
   * Reload when the app-wide halt state changes (a halt tripped or ended
   * elsewhere, or a cancel at the broker got its answer).
   */
  private readonly activeKey = computed(() =>
    this.state
      .active()
      .map((h) => `${h.id}:${h.halt}:${(h.cancels ?? []).map((c) => c.status).join()}`)
      .join(','),
  );
  protected readonly auto = autoRefresh(() => [this.halts], { triggers: [this.activeKey] });

  /** A kill switch is on: the page head turns red, like the session strip. */
  protected readonly killOn = computed(() => this.active().some((h) => h.kind === 'kill'));

  /**
   * A kill switch already covers the portfolio on screen: the Stop trading
   * card folds to a small link, so Resume is the one big action (AO-18).
   */
  protected readonly killHere = computed(() => {
    const meId = this.session.me()?.user_id ?? null;
    const picked = this.portfolios.current()?.id ?? null;
    return this.active().some(
      (h) =>
        h.kind === 'kill' &&
        (h.scope === 'global' ||
          (h.scope === 'user' && h.user_id === meId) ||
          (h.scope === 'portfolio' && h.portfolio_id === picked)),
    );
  });

  /** People's names for an admin, who sees halts others started. */
  private readonly people = resource({
    params: () => (this.session.isAdmin() ? true : undefined),
    loader: () => this.users.list(),
  });
  private readonly names = computed(
    () =>
      new Map(
        this.people.hasValue()
          ? (this.people.value() ?? []).map((u) => [u.id, u.display_name] as const)
          : [],
      ),
  );
  private readonly meId = computed(() => this.session.me()?.user_id ?? null);

  protected readonly busyId = signal<number | null>(null);

  /** Where the Stop trading sheet starts: the portfolio on screen. */
  protected readonly onScreen = computed(
    () => this.portfolios.current()?.name ?? t('all your portfolios'),
  );

  protected readonly runbookUrl = BROKER_RUNBOOK_URL;
  protected readonly kindLabel = HALT_KIND_LABEL;
  protected readonly stopsLabel = HALT_STOPS_LABEL;
  protected readonly action = haltAction;
  /** Who the halt covers, with portfolio names instead of ids (UX-17). */
  protected readonly scopeText = (h: Pick<HaltView, 'scope' | 'portfolio_id' | 'user_id'>) =>
    this.state.scopeText()(h);
  protected readonly haltKey = (h: HaltView) => String(h.id);
  /** "You, 10 Oct 15:39": who started a halt and when, in words. */
  protected readonly started = (h: HaltView) => startedText(h, this.meId(), this.names());

  /** One sentence from the list: whether trading is stopped, and how much history there is. */
  protected readonly standfirst = computed(() => {
    if (!this.halts.hasValue()) {
      return this.allScopes()
        ? t('Every halt on the server, for every person and portfolio.')
        : t(
            'Halts stop new orders before they reach the broker. Stop trading is the one you turn on yourself.',
          );
    }
    const n = this.active().length;
    const past = this.past().length;
    const history =
      past === 0
        ? t('no past halts')
        : past === 1
          ? t('1 past halt')
          : t('{n} past halts', { n: past });
    const History = history[0].toUpperCase() + history.slice(1);
    if (this.killOn()) {
      return n === 1
        ? t('Trading is stopped. 1 halt active, {history}.', { history })
        : t('Trading is stopped. {n} halts active, {history}.', { n, history });
    }
    if (n) {
      const held =
        n === 1
          ? t('1 halt holds some orders back.')
          : t('{n} halts hold some orders back.', { n });
      return `${held} ${History}.`;
    }
    return `${t('Trading is not halted.')} ${History}.`;
  });

  /** Kind, when and how long lead; who and why sit in the row's detail. */
  protected readonly pastColumns: TableColumn<HaltView>[] = [
    {
      key: 'kind',
      label: msg('Kind'),
      value: (h) => t(HALT_KIND_LABEL[h.kind]),
      mobile: 'title',
      facet: true,
    },
    { key: 'tripped_at', label: msg('Started'), format: 'datetime', mobile: 'inline' },
    {
      key: 'lasted',
      label: msg('Lasted'),
      format: 'duration',
      value: (h) => haltMs(h),
      duration: (h) => haltMs(h),
      mobile: 'figure',
    },
    { key: 'scope', label: msg('Scope'), value: this.scopeText, facet: true },
    // All new orders, or new buys only (REQ-EXEC-HALT-11).
    { key: 'halt', label: msg('Stops'), value: (h) => t(HALT_STOPS_LABEL[h.halt]), facet: true },
    // OPS-XC-7: a halt on real money carries the LIVE stamp, as the server recorded it.
    {
      key: 'real_money',
      label: msg('Money'),
      format: 'mode',
      live: (h) => h.real_money === true,
      priority: 2,
    },
    { key: 'reason', label: msg('Reason'), priority: 3, group: msg('Why') },
    { key: 'clear_reason', label: msg('Why it ended'), priority: 3, group: msg('Why') },
    {
      key: 'started_by',
      label: msg('Started by'),
      value: (h) => startedText(h, this.meId(), this.names()),
      priority: 3,
      group: msg('Who'),
    },
    {
      key: 'ended_by',
      label: msg('Ended'),
      value: (h) => endedText(h, this.meId(), this.names()),
      priority: 3,
      group: msg('Who'),
    },
  ];

  constructor() {
    void this.portfolios.load();
  }

  /** What ending this halt needs: global halts are the admins'. */
  protected endPermission(h: HaltView): Permission {
    if (h.scope === 'global') return 'killswitch.global';
    return haltAction(h) === 'resume' ? 'killswitch.resume' : 'risk.reset';
  }

  /** Real money under this scope: the halt's portfolio, or any of the caller's. */
  /** A halt on real money: the LIVE stamp in the list, brass on its sheet (OPS-XC-7). */
  protected isLive(h: HaltView): boolean {
    return h.real_money === true || this.liveFor(h.scope, h.portfolio_id);
  }

  private liveFor(scope: KillScope, portfolioId: string | null): boolean {
    if (scope === 'portfolio') {
      return this.portfolioOptions().some((p) => p.id === portfolioId && p.trading === 'live');
    }
    return this.anyLive();
  }

  private async reload(): Promise<void> {
    this.halts.reload();
    await this.state.refresh();
  }

  /** Open the Stop trading sheet, the same one the session strip opens. */
  protected stop(): void {
    this.stopTrading.open.set(true);
  }

  /** Numbers each opening of the resume sheet. */
  private resumeOpening = 0;

  async resume(h: HaltView): Promise<void> {
    const sheet = this.resumeSheet();
    const live = this.isLive(h);
    const opened = sheet.open({
      live,
      lines: [
        { label: msg('Scope'), value: this.scopeText(h) },
        { label: msg('Starts again'), value: t(HALT_STOPS_LABEL[h.halt]) },
        { label: msg('Stopped since'), value: formatDateTime(h.tripped_at) },
        { label: msg('Why it stopped'), value: h.reason || t('None given') },
      ],
    });
    // Roadmap 23.15: the resume checks show above the typed words. Only the
    // latest opening's answer may land: a slow one from an earlier opening
    // would show another check result under this ticket.
    const opening = ++this.resumeOpening;
    this.api.resumeChecks(h.id).then(
      (checks) => opening === this.resumeOpening && sheet.setChecks(checks),
      () => opening === this.resumeOpening && sheet.setChecks('error'),
    );
    const answer = await opened;
    if (answer === null) return;
    this.busyId.set(h.id);
    try {
      // Real money: the code comes first. Paper resumes with the reason only.
      if (!(await this.resumer.resume([h], answer))) return;
      // Names what started again, for whom (REQ-UX-SAFE-11).
      this.toasts.success(
        t('Trading resumed. {scope}: orders go out again from the next trading run.', {
          scope: this.scopeText(h),
        }),
      );
      await this.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busyId.set(null);
    }
  }

  async clear(h: HaltView): Promise<void> {
    // The same ticket as a resume (F8): LIVE stamp and brass when real money trades again.
    const body = await this.resumeSheet().open({
      action: 'clear',
      live: this.isLive(h),
      lines: [
        { label: msg('Scope'), value: this.scopeText(h) },
        { label: msg('Halt'), value: t(HALT_KIND_LABEL[h.kind]) },
        { label: msg('Stopped since'), value: formatDateTime(h.tripped_at) },
        { label: msg('Why it stopped'), value: h.reason || t('None given') },
      ],
    });
    if (!body) return;
    this.busyId.set(h.id);
    try {
      await this.api.clear(h.id, { reason: body.reason ?? '' });
      this.toasts.success(
        t('Halt cleared. {scope}: new orders go out again unless another halt still applies.', {
          scope: this.scopeText(h),
        }),
      );
      await this.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busyId.set(null);
    }
  }
}
