import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';

import {
  type SubscriptionMode,
  type SubscriptionUpdate,
  type SubscriptionView,
  SubscriptionsService,
} from '../../api/subscriptions.service';
import { ConnectionsService } from '../../api/connections.service';
import { followPermission } from '../../core/auth/paper-access';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { type ConfirmOptions, ConfirmService } from '../../core/confirm/confirm.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { MODES, modeLabel } from '../governance-labels';
import { RISK_NOTICE } from '../risk-notice';
import { strategyDisplayName } from '../strategy-names';
import { HelpTip } from '../ui/help-tip';
import { PermissionNote } from '../ui/permission-note';
import {
  blockerDetail,
  gateChecklist,
  isGatedMode,
  lockedModesLine,
  pausedNote,
} from './follow-rules';

let nextId = 0;

/** What a gated switch adds to the request: the reason and the typed portfolio name. */
type Confirmed = Pick<SubscriptionUpdate, 'reason' | 'confirm_portfolio_name'>;

/**
 * How you follow one strategy (M8, UX-31): an on and off switch and the four
 * follow modes (Alerts only, Paper, Approve each trade, Automatic) in one
 * compact row, the current mode's line, and why the gated modes are closed.
 * The same control on Today and on the strategy page.
 *
 * Approve each trade and Automatic ask for a fresh code and show a ticket
 * with the portfolio's PAPER or LIVE stamp, the strategy's author and a link
 * to the current risk notice (REQ-QUAL-COMP-6). Both ask for a reason and
 * for the portfolio's name typed, and the server keeps both in the audit
 * row (REQ-ACCT-SUB-7). Whether real money moves depends on the
 * portfolio's stage, so the words follow the stamp.
 *
 * Project the strategy's name (a link, a status pill) into the head.
 *
 *   <app-follow-control [sub]="s" (changed)="replace($event)">
 *     <a [routerLink]="['/strategies', s.strategy_id]">{{ name }}</a>
 *   </app-follow-control>
 */
@Component({
  selector: 'app-follow-control',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [HelpTip, PermissionNote, TranslatePipe],
  template: `
    <div class="head">
      <div class="name"><ng-content /></div>
      <button
        type="button"
        role="switch"
        class="switch"
        [attr.aria-checked]="current().enabled"
        [attr.aria-label]="'Follow {name}' | t: { name: name() }"
        [disabled]="busy() || !canManage()"
        (click)="toggle()"
      >
        <span class="state">{{ current().enabled ? ('Following' | t) : ('Paused' | t) }}</span>
        <span class="track" aria-hidden="true"><span class="thumb"></span></span>
      </button>
    </div>

    <fieldset
      class="modes"
      [disabled]="!current().enabled || !canManage()"
      [attr.aria-describedby]="lockedLine() ? id + '-locked' : null"
    >
      <legend class="visually-hidden">{{ 'How you follow {name}' | t: { name: name() } }}</legend>
      @for (m of shownModes(); track m.value) {
        <label class="mode" [class.on]="current().mode === m.value">
          <input
            type="radio"
            [name]="id + '-mode'"
            [value]="m.value"
            [checked]="current().mode === m.value"
            [disabled]="busy() || (gated(m.value) && !canAuto())"
            (change)="setMode(m.value)"
          />
          {{ m.label | t }}
        </label>
      }
    </fieldset>

    <app-permission-note [permission]="permission()" />
    @if (paused(); as note) {
      <p class="note callout" data-tone="warn">{{ note }}</p>
    }
    @if (showHelp()) {
      <p class="help">{{ help() | t }} <app-help-tip [term]="modeWord()" /></p>
    }
    @if (lockedLine(); as line) {
      <p class="why" [id]="id + '-locked'" [class.visually-hidden]="compact()">
        {{ line }}
        @if (!compact()) {
          <app-help-tip term="Paper" />
        }
      </p>
    }
    @if (detail(); as d) {
      <p class="why">{{ d }}</p>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
    }
    .head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3);
    }
    .name {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      min-width: 0;
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    /* A 36x20 pill switch, on in accent, its word on the left. */
    .switch {
      display: inline-flex;
      flex: none;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      padding: 0 var(--space-1);
      border: 0;
      background: none;
      color: var(--ink-2);
      cursor: pointer;
      font-size: var(--text-sm);
      font-weight: var(--weight-label);
    }
    .switch:disabled {
      cursor: not-allowed;
      opacity: 0.5;
    }
    .track {
      position: relative;
      width: 36px;
      height: 20px;
      border-radius: var(--r-pill);
      background: var(--rule-control);
      transition: background-color var(--dur-fast) var(--ease-out);
    }
    .thumb {
      position: absolute;
      top: 2px;
      left: 2px;
      width: 16px;
      height: 16px;
      border-radius: 50%;
      background: var(--raise);
      transition: transform var(--dur-fast) var(--ease-out);
    }
    .switch[aria-checked='true'] .track {
      background: var(--accent);
    }
    .switch[aria-checked='true'] .thumb {
      transform: translateX(16px);
    }
    .state {
      min-width: 2em;
      text-align: right;
    }
    /* The modes: a segmented control. A sunk track, the picked mode a raised
       chip with an accent line and accent text. */
    .modes {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(max(6.5rem, 22%), 1fr));
      gap: 2px;
      margin: 0;
      padding: 3px;
      border: 0;
      border-radius: var(--r-ctl);
      background: var(--sunk);
    }
    .modes:disabled {
      opacity: 0.5;
    }
    .mode {
      position: relative;
      display: flex;
      align-items: center;
      justify-content: center;
      min-height: var(--control-h);
      padding: 0 var(--space-2);
      border: 1px solid transparent;
      border-radius: var(--r-tag);
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-label);
      text-align: center;
      cursor: pointer;
    }
    /* Touch and phones: each mode is a 44px target. The radio fills the
       label, so its hit area grows with it. */
    @include bp.coarse {
      .mode {
        min-height: var(--touch-min);
      }
    }
    @include bp.phone {
      .mode {
        min-height: var(--touch-min);
      }
    }
    .mode input {
      position: absolute;
      inset: 0;
      margin: 0;
      opacity: 0;
      cursor: inherit;
    }
    .mode:has(input:focus-visible) {
      outline: 2px solid var(--accent);
      outline-offset: 1px;
    }
    .mode.on {
      border-color: var(--accent-line);
      background: var(--raise);
      color: var(--accent);
    }
    .help,
    .why {
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
    .why {
      color: var(--muted);
    }
    .note {
      font-size: var(--text-sm);
    }
    @media (max-width: 30rem) {
      .modes {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
    }
  `,
})
export class FollowControl {
  /** The follow to show and change. */
  readonly sub = input.required<SubscriptionView>();
  /** The strategy's name as people read it; defaults to the display name of its id. */
  readonly strategyName = input<string | null>(null);
  /** One line on what the current mode does, with its glossary tip. */
  readonly showHelp = input(true);
  /**
   * In a list that says the unlock line once under it (Today): each row
   * keeps the unlock line for screen readers only and shows how far it has
   * come (old follow-control.ts).
   */
  readonly compact = input(false);
  /** Each change the server accepted, with the updated follow. */
  readonly changed = output<SubscriptionView>();

  private readonly api = inject(SubscriptionsService);
  private readonly session = inject(SessionService);
  private readonly stepUp = inject(StepUpService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly portfolios = inject(PortfolioContextService);
  private readonly connections = inject(ConnectionsService);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  protected readonly id = `follow-${nextId++}`;
  protected readonly modes = MODES;
  /** The follow as shown, updated in place from each change's answer. */
  protected readonly current = linkedSignal(() => this.sub());
  protected readonly busy = signal(false);

  /**
   * Switching on or off and changing modes, by the server's rule: alerts and
   * Paper are open to everyone, what can reach a broker to traders (U-02).
   */
  protected readonly permission = computed(() => {
    const sub = this.current();
    const book = sub.portfolio_id
      ? this.portfolios.options().find((p) => p.id === sub.portfolio_id)
      : null;
    return followPermission(sub.mode, book);
  });
  protected readonly canManage = computed(() => this.session.can(this.permission()));
  /** Automatic trades without asking: its own permission. */
  protected readonly canAuto = computed(() => this.session.can('subscription.auto_enable'));

  protected readonly name = computed(
    () => this.strategyName()?.trim() || strategyDisplayName(this.current().strategy_id),
  );
  /** The line that stands in for the closed gated modes (FR-03), or null. */
  protected readonly lockedLine = computed(() =>
    isGatedMode(this.current().mode) ? null : lockedModesLine(this.current()),
  );
  /** Alerts only and Paper, plus the gated two once the gate opens. */
  protected readonly shownModes = computed(() =>
    this.lockedLine() ? MODES.filter((m) => !isGatedMode(m.value)) : MODES,
  );
  /** Why a gated follow stopped on its own, and how it starts again. */
  protected readonly paused = computed(() => pausedNote(this.current()));
  /** Paper days so far and anything else the gate reported. */
  protected readonly detail = computed(() =>
    this.lockedLine() ? blockerDetail(this.current()) : null,
  );
  protected readonly modeWord = computed(() => modeLabel(this.current().mode));
  protected readonly help = computed(
    () => MODES.find((m) => m.value === this.current().mode)?.help ?? '',
  );

  protected gated(mode: string): boolean {
    return isGatedMode(mode);
  }

  protected async toggle(): Promise<void> {
    const sub = this.current();
    if (this.busy()) return;
    const on = !sub.enabled;
    const body: SubscriptionUpdate = { enabled: on };
    // Switching an automatic follow back on restarts its trades (UX-02).
    if (on && sub.mode === 'auto') {
      const confirmed = await this.confirmAuto(true);
      if (!confirmed) return;
      Object.assign(body, confirmed);
    }
    await this.change(
      body,
      on ? t('{name} is on.', { name: this.name() }) : t('{name} is off.', { name: this.name() }),
    );
  }

  protected async setMode(mode: SubscriptionMode): Promise<void> {
    const sub = this.current();
    if (mode === sub.mode) return;
    let extra: Confirmed | null = {};
    if (mode === 'auto') extra = await this.confirmAuto(false);
    else if (mode === 'approve') extra = await this.confirmApprove();
    else if (mode === 'notify' && sub.paper_days_completed > 0)
      extra = (await this.confirmRestart(sub.paper_days_completed)) ? {} : null;
    if (!extra) {
      this.revert();
      return;
    }
    await this.change(
      { mode, ...extra },
      t('You follow {name} as {mode} now.', { name: this.name(), mode: t(modeLabel(mode)) }),
    );
  }

  /** The portfolio this follow trades, and whether it trades real money. */
  private book() {
    const sub = this.current();
    const book = this.portfolios.options().find((p) => p.id === sub.portfolio_id) ?? null;
    // Unknown portfolio: assume real money, so the ticket errs on the safe side.
    return {
      name: book?.name ?? t('Your portfolio'),
      live: book ? book.trading === 'live' : true,
      kind: book?.kind ?? null,
      connection: book?.broker_connection_id ?? null,
    };
  }

  /**
   * The broker the follow's orders go to, named for the ticket (ACCT-UX-5).
   * A simulated portfolio needs no read. A broker portfolio reads its
   * connection, and a failed read says so instead of guessing.
   */
  private async brokerLine(book: ReturnType<FollowControl['book']>): Promise<string> {
    if (book.kind === 'simulated') return t('Simulated, paper money');
    if (!book.connection) return t('Could not be read');
    try {
      const c = await this.connections.get(book.connection);
      const name = c.label?.trim() || c.provider;
      return book.live ? t('{name} live account', { name }) : t('{name} paper account', { name });
    } catch {
      return t('Could not be read');
    }
  }

  /**
   * The ticket for a gated mode: the strategy, its author (REQ-QUAL-COMP-6),
   * the portfolio, its broker, the mode and the gate's checks (ACCT-UX-5).
   */
  private async gatedTicket(mode: 'auto' | 'approve') {
    const book = this.book();
    return {
      live: book.live,
      lines: [
        { label: t('Strategy'), value: this.name() },
        { label: t('Author'), value: this.current().strategy_author ?? t('Not recorded') },
        { label: t('Portfolio'), value: book.name },
        { label: t('Broker'), value: await this.brokerLine(book) },
        { label: t('Follow'), value: t(modeLabel(mode)) },
        ...gateChecklist(this.current()),
      ],
    };
  }

  /** Alerts only starts the paper-day count again from 0 (PO-01). */
  private confirmRestart(days: number): Promise<boolean> {
    return this.confirm.confirm({
      title: t('Switch to Alerts only?'),
      message:
        days === 1
          ? t('Your 1 paper day starts again from 0.')
          : t('Your {days} paper days start again from 0.', { days }),
      confirmLabel: t('Switch and restart'),
    });
  }

  /** The reason and the typed portfolio name the server checks, or null when cancelled. */
  private async ask(
    options: Omit<ConfirmOptions, 'typedConfirmation' | 'reason' | 'link'>,
    book: { name: string },
  ): Promise<Confirmed | null> {
    const reason = await this.confirm.confirmWithReason({
      ...options,
      typedConfirmation: book.name,
      reason: { label: t('Why are you switching?'), hint: t('Kept in the audit log.') },
      link: { label: t('Read the risk notice'), href: RISK_NOTICE },
    });
    return reason === null ? null : { reason, confirm_portfolio_name: book.name };
  }

  /** A fresh code, then a ticket with the portfolio's name typed and a reason (UX-02, SUB-7). */
  private async confirmAuto(again: boolean): Promise<Confirmed | null> {
    const name = this.name();
    const verb = again ? t('Turn Automatic back on') : t('Turn on Automatic');
    if (
      !(await this.stepUp.ensure(
        again
          ? t('Turn Automatic back on for {name}.', { name })
          : t('Turn on Automatic for {name}.', { name }),
      ))
    )
      return null;
    const book = this.book();
    return this.ask(
      {
        title: again
          ? t('Turn Automatic back on for {name}?', { name })
          : t('Turn on Automatic for {name}?', { name }),
        message: book.live
          ? t(
              'Stonks sends real orders to your broker for this strategy on every trading run, without asking each time. You can switch back to Paper at any time.',
            )
          : t(
              'Stonks places paper orders in {portfolio} for this strategy on every trading run, without asking each time. No real money moves.',
              { portfolio: book.name },
            ),
        confirmLabel: verb,
        tone: book.live ? 'danger' : 'default',
        ticket: await this.gatedTicket('auto'),
      },
      book,
    );
  }

  /** A fresh code, then a ticket with the portfolio's name typed and a reason (SUB-7). */
  private async confirmApprove(): Promise<Confirmed | null> {
    const name = this.name();
    if (!(await this.stepUp.ensure(t('Approve each trade for {name}.', { name })))) return null;
    const book = this.book();
    return this.ask(
      {
        title: t('Approve each trade for {name}?', { name }),
        message: [
          t('After each trading run, the trades this strategy wants wait for you under Approvals.'),
          book.live
            ? t('Nothing goes to your broker until you approve it with a code.')
            : t('Nothing is placed in your paper portfolio until you approve it.'),
          t('Trades you do not approve expire before the next open.'),
        ].join(' '),
        confirmLabel: t('Approve each trade'),
        ticket: await this.gatedTicket('approve'),
      },
      book,
    );
  }

  private async change(body: SubscriptionUpdate, done: string): Promise<void> {
    this.busy.set(true);
    try {
      const updated = await this.api.update(this.current().id, body);
      this.current.set(updated);
      this.changed.emit(updated);
      this.toasts.success(done);
    } catch {
      // The error interceptor already showed the API's message (a cancelled
      // step-up included), so only the radio needs putting back.
      this.revert();
    } finally {
      this.busy.set(false);
    }
  }

  /** Re-check the stored mode's radio after a refusal (the browser moved it). */
  private revert(): void {
    const mode = this.current().mode;
    const radio = [
      ...this.host.nativeElement.querySelectorAll<HTMLInputElement>('input[type="radio"]'),
    ].find((r) => r.value === mode);
    if (radio) radio.checked = true;
  }
}
