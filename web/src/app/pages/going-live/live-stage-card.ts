import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  output,
  resource,
  signal,
} from '@angular/core';

import { LiveService } from '../../api/live.service';
import type { GateDayView, GateReportView, PromotionPreviewView } from '../../api/models';
import { actorWords } from '../../shared/actor-name';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import {
  formatDate,
  formatDateTime,
  formatNumber,
  formatPercent,
  formatQuantity,
} from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import {
  CHECK_STATE_PILL,
  CHECK_STATE_WORDS,
  type CheckState,
  type LiveStage,
  STAGES,
  checkLabel,
  checkState,
  checkText,
  dirtyReasons,
  lowerStages,
  stageWords,
} from '../../shared/live-stages';
import { RISK_NOTICE, RISK_POINTS } from '../../shared/risk-notice';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { SideTag } from '../../shared/ui/side-tag';
import { TickerName } from '../../shared/ticker/ticker-name';
import { previewOutcome } from './live-preview-panel';

const REASON_MAX = 500;

const ORDER_TYPE_WORDS: Record<string, string> = {
  market: msg('Market order'),
  limit: msg('Limit order'),
};

/** The gate's headline numbers, as label and value pairs. */
export function gateFigures(report: GateReportView): { label: string; value: string }[] {
  const m = report.metrics as Record<string, number | null | undefined>;
  const num = (v: number | null | undefined, digits = 0) =>
    v == null ? t('None yet') : formatNumber(v, { digits });
  const pct = (v: number | null | undefined) =>
    v == null ? t('None yet') : formatPercent(v, { digits: 1 });
  return [
    { label: msg('Sessions'), value: num(m['sessions']) },
    { label: msg('Clean in a row'), value: num(m['clean_streak']) },
    { label: msg('Rejected'), value: pct(m['reject_rate']) },
    {
      label: msg('Cost gap'),
      value:
        m['tca_gap_bps'] == null ? t('None yet') : t('{n} bps', { n: num(m['tca_gap_bps'], 1) }),
    },
    { label: msg('Tracking error'), value: pct(m['tracking_error']) },
    { label: msg('Broker link up'), value: pct(m['uptime']) },
  ];
}

/** One check of a gate report a stage change kept. */
export interface KeptCheck {
  name: string;
  passed: boolean | null;
  detail: string;
}

/**
 * The checks of the gate report a promotion passed (REQ-EXEC-STAGE-13),
 * read from the stored report. Empty for a demotion or an older row.
 */
export function keptChecks(report: Record<string, unknown> | null | undefined): KeptCheck[] {
  const checks = report?.['checks'];
  if (!Array.isArray(checks)) return [];
  return checks
    .filter((c): c is Record<string, unknown> => typeof c === 'object' && c !== null)
    .map((c) => ({
      name: String(c['name'] ?? ''),
      passed: typeof c['passed'] === 'boolean' ? c['passed'] : null,
      detail: String(c['detail'] ?? ''),
    }));
}

/** The order preview kept with a move up, in one line (REQ-EXEC-STAGE-9). */
export function keptPreviewText(kept: PromotionPreviewView): string {
  if (!kept.preview) {
    return t('No order preview at that moment: {why}.', {
      why: t(kept.reason ?? 'no reason given'),
    });
  }
  return t('Order preview at that moment: {outcome}', { outcome: previewOutcome(kept.preview) });
}

/**
 * A live portfolio's stage (roadmap 19.9; the ladder itself is at the top of
 * Going live, U-15): what moving up needs (the gate report, checked now), the
 * last sessions' gate metrics, moving down, and the stage changes.
 *
 * Moving up needs every check met, a reason, the next stage's name typed
 * again and a fresh code. Moving down needs a reason only: it only lowers
 * risk. A week that is not clean sends an alert and never moves the stage.
 */
@Component({
  selector: 'app-live-stage-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TickerName,
    PermissionNote,
    SideTag,
    StatusPill,
    ErrorState,
    LoadingState,
    TranslatePipe,
  ],
  templateUrl: './live-stage-card.html',
  styleUrl: './live-stage-card.scss',
})
export class LiveStageCard {
  private readonly live = inject(LiveService);
  private readonly confirm = inject(ConfirmService);
  private readonly stepUp = inject(StepUpService);
  private readonly toasts = inject(ToastService);
  private readonly session = inject(SessionService);
  private readonly ctx = inject(PortfolioContextService);

  readonly portfolioId = input.required<string>();
  readonly portfolioName = input.required<string>();
  /** The stage each time it loads or changes, so the page can show brass only for real money. */
  readonly stageChange = output<LiveStage>();

  protected readonly canManage = computed(() => this.session.can('live.manage'));
  protected readonly canTrade = computed(() => this.session.can('portfolio.trade'));
  protected readonly reasonMax = REASON_MAX;
  protected readonly words = stageWords;
  protected readonly checkLabel = checkLabel;
  /** Where a check stands, in plain words (U-15). */
  protected readonly checkDetail = (c: Parameters<typeof checkText>[0]) =>
    checkText(c, this.session.isAdmin());
  protected readonly noFigure = () => t('None yet');
  protected readonly checkState = checkState;
  protected readonly checkWords = CHECK_STATE_WORDS;
  protected readonly checkPill = CHECK_STATE_PILL;
  /** "You", a name or "Stonks", never an id (REQ-UX-AUDIT-1). */
  protected readonly who = (c: { actor: string; actor_name?: string | null }) =>
    actorWords(c.actor, c.actor_name, this.session.me()?.user_id);
  protected readonly date = formatDate;
  protected readonly dateTime = formatDateTime;
  protected readonly keptChecks = keptChecks;
  protected readonly quantity = formatQuantity;
  protected readonly keptPreview = keptPreviewText;

  protected readonly stage = resource({
    params: () => ({ id: this.portfolioId() }),
    loader: ({ params }) => this.live.stage(params.id),
  });
  protected readonly report = resource({
    params: () => ({ id: this.portfolioId() }),
    loader: ({ params }) => this.live.gateReport(params.id),
  });

  /** A setting the gate checks read changed next to this card. */
  reloadChecks(): void {
    this.report.reload();
  }

  protected readonly current = computed(() =>
    this.stage.hasValue() ? (this.stage.value().stage as LiveStage) : null,
  );
  private readonly announce = effect(() => {
    const s = this.current();
    if (s) this.stageChange.emit(s);
  });
  /** The stages this portfolio walks: Practice in place of Broker paper at an
   * exchange with no paper account. */
  private readonly walked = computed<readonly LiveStage[]>(() =>
    this.stage.hasValue() ? ((this.stage.value().path as LiveStage[]) ?? STAGES) : STAGES,
  );
  protected readonly figures = computed(() =>
    this.report.hasValue() ? gateFigures(this.report.value()) : [],
  );
  /** Newest session first. */
  protected readonly days = computed<GateDayView[]>(() =>
    this.stage.hasValue() ? [...this.stage.value().days].reverse() : [],
  );
  protected readonly dirty = (day: GateDayView) => dirtyReasons(day);
  /** Why a session was not clean, in the console language. */
  protected dirtyText(day: GateDayView): string {
    return dirtyReasons(day)
      .map((r) => t(r))
      .join(', ');
  }

  // ---- the exchange's own check of each order type (REQ-LEAD-COIN-18) ------

  /** Only at Practice, and only where the exchange can check without placing. */
  protected readonly orderChecks = computed(() => {
    const oc = this.stage.hasValue() ? this.stage.value().order_checks : null;
    return oc?.order_types.length ? oc : null;
  });
  protected readonly orderCheckRows = computed(() => {
    const oc = this.orderChecks();
    return (oc?.order_types ?? []).map((type) => {
      const found = oc?.checks.find((c) => c.order_type === type) ?? null;
      const state: CheckState = found ? (found.passed ? 'pass' : 'fail') : 'none';
      return { type, label: ORDER_TYPE_WORDS[type] ?? type, found, state };
    });
  });
  protected readonly checking = signal(false);

  async checkOrders(): Promise<void> {
    if (this.checking() || !this.canTrade()) return;
    this.checking.set(true);
    try {
      this.stage.set(await this.live.checkOrders(this.portfolioId()));
      this.report.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.checking.set(false);
    }
  }

  // ---- moving up ----------------------------------------------------------

  protected readonly upReason = signal('');
  protected readonly upTried = signal(false);
  protected readonly movingUp = signal(false);
  protected readonly upError = computed(() => {
    const r = this.upReason();
    if (!r.trim()) return t('Say why now. It is kept with the change.');
    if (r.length > REASON_MAX) return t('At most {n} characters.', { n: REASON_MAX });
    return null;
  });
  protected readonly canMoveUp = computed(
    () =>
      this.canManage() &&
      this.report.hasValue() &&
      this.report.value().passed &&
      this.report.value().target != null &&
      !this.movingUp(),
  );

  async moveUp(): Promise<void> {
    this.upTried.set(true);
    if (!this.canMoveUp() || this.upError() || !this.report.hasValue()) return;
    const report = this.report.value();
    const target = report.target as LiveStage;
    const to = stageWords(target);
    const label = t(to.label);
    const name = this.portfolioName();
    const ok = await this.confirm.confirm({
      title: t('Move {name} to {stage}?', { name, stage: label }),
      message: to.live
        ? t('Real money moves from the next trading run, within the allocation you set.')
        : target === 'exchange_practice'
          ? t(
              "Stonks fills orders itself at the exchange's current prices from the next trading run. No order is placed.",
            )
          : t("Orders go to the broker's paper account from the next trading run."),
      confirmLabel: t('Move to {stage}', { stage: label }),
      tone: to.live ? 'danger' : 'default',
      typedConfirmation: label,
      // The first step into real money says the risk notice again (REQ-ACCT-REG-7).
      ...(to.live && !stageWords(report.from_stage).live
        ? {
            points: RISK_POINTS,
            link: { label: t('Read the risk notice'), href: RISK_NOTICE },
          }
        : {}),
      ticket: {
        kind: t('Stage change'),
        live: to.live,
        lines: [
          { label: t('Portfolio'), value: name },
          { label: t('Now'), value: t(stageWords(report.from_stage).label) },
          { label: t('Next'), value: label },
          {
            label: t('Checks'),
            value: t('{n} met', { n: report.checks.filter((c) => c.passed).length }),
          },
          { label: t('Reason'), value: this.upReason().trim(), text: true },
        ],
      },
    });
    if (!ok) return;
    if (!(await this.stepUp.ensure(t('Move to the next stage')))) return;
    this.movingUp.set(true);
    try {
      const view = await this.live.promote(this.portfolioId(), {
        to_stage: target,
        reason: this.upReason().trim(),
        confirm: target,
      });
      this.stage.set(view);
      // Every page stamps PAPER or LIVE from this list.
      void this.ctx.stageMoved(view);
      this.report.reload();
      this.upReason.set('');
      this.upTried.set(false);
      this.toasts.success(t('{name} is now at {stage}.', { name, stage: label }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.movingUp.set(false);
    }
  }

  // ---- moving down --------------------------------------------------------

  protected readonly lower = computed(() => {
    const s = this.current();
    return s ? lowerStages(s, this.walked()) : [];
  });
  protected readonly downTo = linkedSignal<LiveStage | null>(() => {
    const options = this.lower();
    return options.length ? options[options.length - 1] : null;
  });
  protected readonly downReason = signal('');
  protected readonly downTried = signal(false);
  protected readonly movingDown = signal(false);
  protected readonly downError = computed(() => {
    const r = this.downReason();
    if (!r.trim()) return t('Say why. It is kept with the change.');
    if (r.length > REASON_MAX) return t('At most {n} characters.', { n: REASON_MAX });
    return null;
  });

  async moveDown(): Promise<void> {
    this.downTried.set(true);
    const target = this.downTo();
    if (!target || this.downError() || this.movingDown() || !this.canTrade()) return;
    const to = stageWords(target);
    const label = t(to.label);
    const name = this.portfolioName();
    const ok = await this.confirm.confirm({
      title: t('Move {name} down to {stage}?', { name, stage: label }),
      message: to.live
        ? t('It keeps trading real money at the lower stage.')
        : t('New real-money orders stop. Sales that close positions still go out.'),
      confirmLabel: t('Move down to {stage}', { stage: label }),
      ticket: {
        kind: t('Stage change'),
        // Real money when the lower stage still trades it (Real money, small).
        live: to.live,
        lines: [
          { label: t('Portfolio'), value: name },
          { label: t('Now'), value: t(stageWords(this.current() ?? '').label) },
          { label: t('Next'), value: label },
          { label: t('Reason'), value: this.downReason().trim(), text: true },
        ],
      },
    });
    if (!ok) return;
    this.movingDown.set(true);
    try {
      const view = await this.live.demote(this.portfolioId(), {
        to_stage: target,
        reason: this.downReason().trim(),
      });
      this.stage.set(view);
      // Every page stamps PAPER or LIVE from this list.
      void this.ctx.stageMoved(view);
      this.report.reload();
      this.downReason.set('');
      this.downTried.set(false);
      this.toasts.success(t('{name} is now at {stage}.', { name, stage: label }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.movingDown.set(false);
    }
  }

  protected onDownTo(value: string): void {
    this.downTo.set(value as LiveStage);
  }
}
