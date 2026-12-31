import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import { LiveService } from '../../api/live.service';
import type { OptionsLiveView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDateTime } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { stageWords } from '../../shared/live-stages';
import { BusyButton } from '../../shared/ui/busy-button';
import { PermissionNote } from '../../shared/ui/permission-note';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';

const REASON_MAX = 500;

export type OptionsLevel = OptionsLiveView['level'];

export const LEVEL_OPTIONS: SegmentOption<OptionsLevel>[] = [
  { value: 'none', label: msg('None') },
  { value: 'covered', label: msg('Covered') },
  { value: 'spreads', label: msg('Spreads') },
  { value: 'naked', label: msg('Naked') },
];

/** The server's own sentences on this card (`options/live/gate.py`), listed for the translation. */
export const OPTIONS_SENTENCES: readonly string[] = [
  msg('No option order opens. Closes still go out.'),
  msg('Covered calls, cash-secured puts, long calls and puts, protective puts.'),
  msg('Everything in covered, plus verticals and iron condors.'),
  msg('Everything in spreads, plus uncovered short puts. Naked calls stay refused.'),
  msg("Live options trade US listed options only, whatever the account's region."),
  msg('the options approval level is none'),
  msg(
    'no option quotes: the broker sent none, so its options market data (the IBKR options data add-on) may be missing',
  ),
  msg('real-money options are turned off for the whole install by an admin (System settings)'),
  msg(
    'This account is held in the EU (EU). Live options here still trade US listed options only: options listed on European exchanges, such as Eurex, are not supported.',
  ),
  msg(
    'This account is held in the UK (UK). Live options here still trade US listed options only: options listed on European exchanges, such as Eurex, are not supported.',
  ),
];

const BELOW_REAL_MONEY = /^the portfolio is at stage (\w+), not live_small or higher$/;

/** Why options are off, with a stage id in console words. */
export function optionsReason(raw: string): string {
  const stage = BELOW_REAL_MONEY.exec(raw)?.[1];
  return stage
    ? t('the portfolio is at {stage}, below Real money, small', {
        stage: t(stageWords(stage).label),
      })
    : t(raw);
}

/** "Real-money options: off" or "Real-money options: on", the card's headline. */
export function optionsHeadline(view: Pick<OptionsLiveView, 'allowed'>): string {
  return view.allowed ? t('Real-money options: on') : t('Real-money options: off');
}

/** The label of a level. */
export function levelLabel(level: string): string {
  const label = LEVEL_OPTIONS.find((o) => o.value === level)?.label;
  return label ? t(label) : level;
}

/**
 * Live options of one real-money portfolio (roadmap 17.8). Off until the
 * portfolio's own trader sets a level with a reason and a fresh code
 * (REQ-LEAD-OPT-5). The card says "Real-money options: off" with every reason
 * (the level, the stage, an admin's off switch for the whole server) and what
 * each level allows. Every option order waits for approval on the Tickets
 * page.
 */
@Component({
  selector: 'app-live-options-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    PermissionNote,
    Segmented,
    StatusPill,
    ErrorState,
    LoadingState,
    TranslatePipe,
  ],
  templateUrl: './live-options-card.html',
  styleUrl: './live-options-card.scss',
})
export class LiveOptionsCard {
  private readonly live = inject(LiveService);
  private readonly confirm = inject(ConfirmService);
  private readonly stepUp = inject(StepUpService);
  private readonly toasts = inject(ToastService);
  private readonly session = inject(SessionService);

  readonly portfolioId = input.required<string>();
  readonly portfolioName = input.required<string>();

  protected readonly canManage = computed(() => this.session.can('live.manage'));
  protected readonly levels = LEVEL_OPTIONS;
  protected readonly reasonMax = REASON_MAX;
  protected readonly headline = optionsHeadline;
  protected readonly label = levelLabel;
  protected readonly dateTime = formatDateTime;
  /** A server reason with stage names in trader words. */
  protected readonly plain = optionsReason;

  protected readonly view = resource({
    params: () => ({ id: this.portfolioId() }),
    loader: ({ params }) => this.live.optionsLive(params.id),
  });

  protected readonly level = linkedSignal<OptionsLevel>(() =>
    this.view.hasValue() ? this.view.value().level : 'none',
  );
  protected readonly reason = signal('');
  protected readonly tried = signal(false);
  protected readonly saving = signal(false);

  protected readonly reasonError = computed(() => {
    const r = this.reason();
    if (!r.trim()) return t('Say why. It goes in the audit log.');
    if (r.length > REASON_MAX) return t('At most {n} characters.', { n: REASON_MAX });
    return null;
  });
  protected readonly changed = computed(
    () => this.view.hasValue() && this.view.value().level !== this.level(),
  );
  protected readonly allows = computed(() => {
    if (!this.view.hasValue()) return '';
    return this.view.value().levels.find((l) => l.level === this.level())?.allows ?? '';
  });

  async save(): Promise<void> {
    this.tried.set(true);
    if (!this.changed() || this.reasonError() || this.saving() || !this.canManage()) return;
    if (!this.view.hasValue()) return;
    const before = this.view.value();
    const to = this.level();
    const ok = await this.confirm.confirm({
      title: t('Set the options level of {name} to {level}?', {
        name: this.portfolioName(),
        level: levelLabel(to),
      }),
      message: t(
        'Options also need a portfolio that trades real money. Every option order waits for your approval.',
      ),
      confirmLabel: t('Set options level'),
      tone: 'danger',
      ticket: {
        kind: t('Options approval'),
        live: true,
        lines: [
          { label: t('Portfolio'), value: this.portfolioName() },
          { label: t('Now'), value: levelLabel(before.level) },
          { label: t('New'), value: levelLabel(to) },
          { label: t('Reason'), value: this.reason().trim(), text: true },
        ],
      },
    });
    if (!ok) return;
    if (!(await this.stepUp.ensure(t('Set the options approval level')))) return;
    this.saving.set(true);
    try {
      const saved = await this.live.setOptionsApproval(this.portfolioId(), {
        level: to,
        reason: this.reason().trim(),
      });
      this.view.set(saved);
      this.reason.set('');
      this.tried.set(false);
      this.toasts.success(
        t('The options level of {name} is {level}.', {
          name: this.portfolioName(),
          level: levelLabel(to),
        }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.saving.set(false);
    }
  }
}
