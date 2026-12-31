import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  resource,
  signal,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Draft, TrialCheckView } from '../../api/models';
import { StrategiesService } from '../../api/strategies.service';
import { JobsApiService } from '../../api/jobs-api.service';
import { StudioService } from '../../api/studio.service';
import { SubscriptionsService } from '../../api/subscriptions.service';
import { SystemService } from '../../api/system.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRunText } from '../../core/schedule/first-run';
import { TradingDayService } from '../../core/schedule/trading-day.service';
import { ToastService } from '../../core/notify/toast.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { demoteOptions, followerBooks, promoteThroughGate } from '../../shared/governance';
import { LIFECYCLE, ON_TRIAL_RULE } from '../../shared/governance-labels';
import { formatDate } from '../../core/format/format';
import { say } from './flow/flow-model';
import { type TestResult, newestTest, testStand } from './last-test';
import { StageBar } from '../strategies/stage-bar';
import { PermissionNote } from '../../shared/ui/permission-note';
import { StatusChangeDialog, type TicketBook } from '../../shared/ui/status-change-dialog';
import { offText } from '../../shared/off-steps';
import { StatusPill } from '../../shared/ui/status-pill';

/** How many of the names will never trade, and up to 5 of them. Null when all do. */
export function untradedText(c: TrialCheckView): string | null {
  if (!c.n_untraded) return null;
  const names = c.untraded.join(', ');
  const rest = c.n_untraded - c.untraded.length;
  return t(
    'The daily trading run does not trade some of its stocks ({n} of {total}): {names}. They will never give a trade.',
    {
      n: c.n_untraded,
      total: c.n_names,
      names: rest > 0 ? t('{names} and {n} more', { names, n: rest }) : names,
    },
  );
}

type Stage = 'draft' | 'shadow' | 'active' | 'retired';

/**
 * Ship a draft: put it on trial (the system paper-tests it on its own test
 * book), then approve it (it trades for its followers from the next run) or put it
 * back on trial. Every step asks first. Same words as the strategy page
 * (`shared/governance-labels.ts`, docs/design/vocabulary.md).
 */
@Component({
  selector: 'app-draft-ship',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, StatusPill, StatusChangeDialog, PermissionNote, StageBar, TranslatePipe],
  templateUrl: './draft-ship.html',
  styleUrl: './draft-ship.scss',
})
export class DraftShip {
  private readonly studio = inject(StudioService);
  private readonly jobsApi = inject(JobsApiService);
  private readonly strategies = inject(StrategiesService);
  private readonly dialog = viewChild.required(StatusChangeDialog);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly session = inject(SessionService);
  private readonly system = inject(SystemService);
  private readonly subscriptions = inject(SubscriptionsService);
  private readonly portfolioCtx = inject(PortfolioContextService);

  private readonly tradingDay = inject(TradingDayService);

  readonly draft = input.required<Draft>();
  /** The tab is open: only then is the daily run's list asked for. */
  readonly shown = input(true);
  readonly ensureSaved = input<() => Promise<boolean>>(() => Promise.resolve(true));
  /** The draft as the API returned it after a register / enable / disable. */
  readonly changed = output<Draft>();
  /** What to do before the trial lives on another tab. */
  readonly goTo = output<'build' | 'test'>();

  protected readonly onTrialRule = ON_TRIAL_RULE;

  protected readonly busy = signal(false);
  protected readonly labels = LIFECYCLE;
  /** The draft's owner may put it on trial (`strategy.trial`, NB-02). */
  protected readonly canTrial = computed(() => this.session.can('strategy.trial'));
  /** The owner of the draft approves it and steps it back (S10). */
  protected readonly canShip = computed(() => this.session.can('strategy.go_live'));

  protected readonly stage = computed<Stage>(() => {
    const d = this.draft();
    if (d.status !== 'registered') return 'draft';
    return d.strategy_status ?? 'shadow';
  });
  protected readonly enabled = computed(() => this.stage() === 'active');
  protected readonly strategyId = computed(() => this.draft().registered_strategy_id ?? '');

  /** The stage bar's status: the draft, or the strategy's own status. */
  protected readonly barStatus = computed(() => {
    const stage = this.stage();
    return stage === 'draft' ? ('draft' as const) : stage;
  });

  /** Names the daily trading run does not trade, read before Put on trial (REQ-FLOW-TEST-10). */
  private readonly trialCheck = resource({
    params: () =>
      this.shown() && this.stage() === 'draft' && this.draft().kind === 'rule' && this.canTrial()
        ? { id: this.draft().id, at: this.draft().updated_at }
        : undefined,
    loader: ({ params }) => this.studio.trialCheck(params.id),
  });
  protected readonly untraded = computed(() =>
    this.trialCheck.hasValue() ? untradedText(this.trialCheck.value()) : null,
  );
  /** The draft's newest test, read each time the tab opens (U-18). */
  private readonly tests = resource({
    params: () =>
      this.shown() && this.stage() === 'draft' && this.canTrial()
        ? { id: this.draft().id, at: this.draft().updated_at }
        : undefined,
    loader: async ({ params }) => {
      const jobs = await this.studio.jobs(params.id);
      const run = newestTest(jobs);
      // The list says which tests there are, never what they found.
      const found = run ? (await this.jobsApi.get(run.job.id)).result : null;
      return testStand(jobs, (found as TestResult | null) ?? null);
    },
  });
  protected readonly stand = computed(() => (this.tests.hasValue() ? this.tests.value() : null));
  protected readonly testsFailed = computed(() => !!this.tests.error());
  /** "Quick test, Dec 31, 2026." */
  protected readonly standSource = computed(() => {
    const s = this.stand();
    if (!s?.source) return '';
    const day = { day: formatDate(s.finishedAt) };
    if (s.source === 'lab') return t('Lab run, {day}.', day);
    return s.source === 'quick' ? t('Quick test, {day}.', day) : t('Backtest, {day}.', day);
  });

  /** Its own list, what is off and a pace the daily run does not keep. */
  protected readonly ownList = computed(() =>
    this.trialCheck.hasValue() ? (this.trialCheck.value().own_list ?? null) : null,
  );
  protected readonly offSteps = computed(() =>
    this.trialCheck.hasValue() ? offText(this.trialCheck.value().off) : null,
  );
  /** What the trial shows to everyone: notes, hypothesis and private lists (REQ-FLOW-SHARE-3). */
  protected readonly seenByAll = computed(() => {
    if (!this.trialCheck.hasValue()) return null;
    const c = this.trialCheck.value();
    const seen = {
      notes: c.notes?.trim() ?? '',
      hypothesis: c.hypothesis?.trim() ?? '',
      lists: c.private_lists ?? [],
    };
    return seen.notes || seen.hypothesis || seen.lists.length ? seen : null;
  });
  /** The private lists the person said yes to opening. Another draft starts again. */
  protected readonly agreed = linkedSignal<string, ReadonlySet<string>>({
    source: () => this.draft().id,
    computation: () => new Set(),
  });
  protected readonly listsAgreed = computed(() =>
    (this.seenByAll()?.lists ?? []).every((l) => l.yours && this.agreed().has(l.id)),
  );
  protected agree(id: string, yes: boolean): void {
    this.agreed.update((ids) => {
      const next = new Set(ids);
      if (yes) next.add(id);
      else next.delete(id);
      return next;
    });
  }
  protected readonly slower = computed(() =>
    this.trialCheck.hasValue() ? say(this.trialCheck.value().slower) : '',
  );
  protected readonly trialCheckFailed = computed(() => !!this.trialCheck.error());
  /** When the next trading run reads a strategy on trial (REQ-FLOW-TEST-9). */
  protected readonly nextRun = computed(() =>
    nextRunText(this.tradingDay.jobs(), this.tradingDay.schedulerStopped()),
  );

  async register(): Promise<void> {
    if (!this.canTrial() || !this.listsAgreed()) return;
    const d = this.draft();
    const lists = this.seenByAll()?.lists ?? [];
    const ok = await this.confirm.confirm({
      title: t('Put {name} on trial?', { name: d.name }),
      message: t(
        'The saved rules become a strategy on trial. The system paper-tests it every run, with no real money. You can follow it with Alerts only right away. Later edits to the draft do not change it.',
      ),
      points: [
        ...(this.stand() && !this.stand()!.ready ? [this.stand()!.verdict] : []),
        ...(this.untraded() ? [this.untraded()!] : []),
        ...(this.offSteps() ? [this.offSteps()!] : []),
        ...(this.slower() ? [this.slower()] : []),
        ...(lists.length
          ? [
              t('Your private list opens to people who can see it: {names}.', {
                names: lists.map((l) => l.name).join(', '),
              }),
            ]
          : []),
        t(
          'Everyone on this install will see its name, rules and results. Your draft stays private.',
        ),
        d.kind === 'code'
          ? t(
              'It starts without robustness reports, even if you tested it here. Approving it will need an override.',
            )
          : t(
              "If your newest lab run with the Full tests passed on these rules, it takes that run's robustness reports. Otherwise it starts without them, and approving it will need an override.",
            ),
      ],
      confirmLabel: t(LIFECYCLE.paper.label),
    });
    if (!ok) return;
    this.busy.set(true);
    try {
      if (!(await this.ensureSaved()())) return;
      const next = await this.studio.register(
        d.id,
        lists.length ? { open_lists: lists.map((l) => l.id) } : undefined,
      );
      // The draft's own name, never the registry id (UX-27).
      this.toasts.success(LIFECYCLE.paper.done(d.name));
      this.changed.emit(next);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  /** Same approval check as approving in Strategies: report first, override on a 409. */
  async enable(): Promise<void> {
    if (!this.canShip()) return;
    const id = this.strategyId();
    const draftId = this.draft().id;
    const name = this.draft().name;
    const next = await promoteThroughGate({
      id,
      name,
      dialog: this.dialog(),
      toasts: this.toasts,
      golive: () => this.strategies.golive(id),
      promote: (body) => this.studio.enable(draftId, body, true),
      broker: () => this.system.broker(),
      followers: () => this.followers(id),
      title: t('Approve {name}?', { name }),
      message: t('It trades for its followers from the next trading run.'),
      confirmLabel: t(LIFECYCLE.live.label),
      busy: (on) => this.busy.set(on),
    });
    if (!next) return;
    this.toasts.success(LIFECYCLE.live.done(name));
    this.changed.emit(next);
  }

  async disable(): Promise<void> {
    if (!this.canShip()) return;
    const name = this.draft().name;
    const body = await this.dialog().open(demoteOptions('pause', name));
    if (!body) return;
    this.busy.set(true);
    try {
      const next = await this.studio.disable(this.draft().id, body);
      this.toasts.success(LIFECYCLE.pause.done(name));
      this.changed.emit(next);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  /** Your portfolios that trade it (not alerts only), each stamped, for the approval ticket. */
  private async followers(id: string): Promise<TicketBook[]> {
    return followerBooks(id, await this.subscriptions.list(), this.portfolioCtx.options());
  }
}
