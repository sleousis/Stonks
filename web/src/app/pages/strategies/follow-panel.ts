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

import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { StrategyStatus } from '../../api/models';
import { type SubscriptionView, SubscriptionsService } from '../../api/subscriptions.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ApiError, errorMessage } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { BuyCheck } from '../../shared/buy-check/buy-check';
import { FollowControl } from '../../shared/follow/follow-control';
import { type FollowMode, FollowStart, followedText } from '../../shared/follow/follow-start';
import { MODES, type ModeOption, ON_TRIAL_RULE, modeLabel } from '../../shared/governance-labels';
import { liveReads } from '../../shared/live-reads';
import { offText } from '../../shared/off-steps';
import { RISK_NOTICE, RISK_POINTS } from '../../shared/risk-notice';
import { strategyDisplayName } from '../../shared/strategy-names';
import { keepLoaded } from '../../shared/ui/data-table/keep-latest';
import { HelpTip } from '../../shared/ui/help-tip';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { PermissionNote } from '../../shared/ui/permission-note';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StrategyMute } from '../../shared/ui/strategy-mutes';

/** The starting modes, in the same words as the follow control (UX-31). */
export const FOLLOW_MODES = MODES.filter(
  (m): m is ModeOption & { value: FollowMode } => m.value === 'notify' || m.value === 'paper',
);

/**
 * Strategy page: follow this strategy (M8). Not followed yet: start with
 * Alerts only, or Paper in one of your portfolios, open to everyone who
 * signed up (U-02). The starting mode is the guide's own (`FollowStart`). Followed: the same
 * follow control as Today, one per portfolio, to switch it on or off and
 * change the mode (Approve each trade and Automatic open after 20 trading
 * days on Paper and ask for a code).
 */
@Component({
  selector: 'app-follow-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    BuyCheck,
    FollowControl,
    HelpTip,
    ModeStamp,
    PermissionNote,
    ErrorState,
    LoadingState,
    StrategyMute,
    RefreshNote,
  ],
  template: `
    <section class="panel" aria-labelledby="follow-title">
      <div class="panel-head">
        <h2 id="follow-title">{{ 'Follow' | t }}</h2>
      </div>
      @if (shown() && subs.error()) {
        <app-refresh-note (retry)="subs.reload()" />
      }
      @if (loadError(); as err) {
        <app-error-state
          [title]="'Could not load what you follow' | t"
          [error]="err"
          (retry)="subs.reload()"
        />
      } @else if (!shown() || (!mine().length && !start.ready())) {
        <app-loading-state [label]="'Loading what you follow' | t" [rows]="2" />
      } @else if (mine().length) {
        <div class="panel-body following">
          @if (offSteps(); as text) {
            <p class="book-note callout off-steps" data-tone="warn">{{ text }}</p>
          }
          <p class="lead">{{ followLine() }}</p>
          @if (status() === 'shadow' && trades()) {
            <p class="muted days">{{ 'It trades for you only once it is approved.' | t }}</p>
          }
          @if (daysLine(); as line) {
            <p class="muted days">{{ line }}</p>
          }
          <!-- REQ-NOTIF-PREF-2: mute this strategy's alerts outside the Inbox. -->
          <app-strategy-mute [strategyId]="strategyId()" [strategyName]="name()" />
          <app-buy-check
            [strategyId]="strategyId()"
            [portfolioId]="mine()[0]?.portfolio_id ?? null"
          />
          <h3 class="change-title">{{ 'Change mode' | t }}</h3>
          <ul class="follows" [attr.aria-label]="'Change mode' | t">
            @for (s of mine(); track s.id) {
              <li>
                <app-follow-control [sub]="s" [strategyName]="name()" (changed)="replace($event)">
                  <span>{{
                    s.portfolio_id
                      ? ('In {name}' | t: { name: portfolioName(s.portfolio_id) })
                      : ('No portfolio' | t)
                  }}</span>
                </app-follow-control>
                @if (s.mode !== 'notify') {
                  @for (line of notesFor(s.portfolio_id); track line) {
                    <p class="book-note">{{ line }}</p>
                  }
                }
              </li>
            }
          </ul>
        </div>
      } @else {
        <form
          class="panel-body follow"
          (submit)="$event.preventDefault(); follow()"
          novalidate
          aria-describedby="follow-lead"
        >
          <p id="follow-lead" class="lead">
            {{
              'Get its signals, or let it trade your paper portfolio. Approve each trade and Automatic need a broker portfolio and 20 paper days.'
                | t
            }}
            @if (status() === 'shadow') {
              {{ onTrialRule | t }}
            }
          </p>
          @if (offSteps(); as text) {
            <!-- A stop or gate its author switched off (REQ-FLOW-WIRE-6). -->
            <p class="book-note callout off-steps" data-tone="warn">{{ text }}</p>
          }
          <!-- REQ-QUAL-COMP-6: who made it, and the current risk notice. -->
          <p class="muted author">
            {{
              author()
                ? ('Made by {author}.' | t: { author: author() })
                : ('Its author is not recorded.' | t)
            }}
            {{ 'Signals and strategies are not advice, and trading can lose money.' | t }}
            <a class="text-link" [href]="riskNotice" target="_blank" rel="noopener">{{
              'Read the risk notice' | t
            }}</a>
          </p>
          <fieldset class="modes">
            <legend class="visually-hidden">{{ 'How to follow' | t }}</legend>
            @for (m of modes; track m.value) {
              <!-- The help tip sits beside the label, not in it: it keeps the
                   radio's name to the mode, and a tap on it never picks. -->
              <div class="mode" [class.picked]="mode() === m.value">
                <label class="mode-pick">
                  <input
                    type="radio"
                    name="follow-mode"
                    [value]="m.value"
                    [checked]="mode() === m.value"
                    [disabled]="!canStart()"
                    (change)="start.remember(m.value)"
                  />
                  <span class="mode-text">
                    <strong>{{ m.label | t }}</strong>
                    <span class="muted">{{ m.help | t }}</span>
                  </span>
                </label>
                <app-help-tip [term]="m.label" />
              </div>
            }
          </fieldset>
          @if (mode() === 'paper') {
            @if (portfolios().length === 0) {
              <p class="note callout">
                {{
                  'You have no paper portfolio yet. Follow opens one for you with 100,000 in pretend money.'
                    | t
                }}
              </p>
            } @else {
              <div class="field">
                <label for="follow-portfolio">{{ 'Portfolio' | t }}</label>
                <div class="pick">
                  <select
                    id="follow-portfolio"
                    class="input"
                    [disabled]="!canStart()"
                    [value]="portfolioId()"
                    (change)="portfolioId.set($any($event.target).value)"
                  >
                    @for (p of portfolios(); track p.id) {
                      <option [value]="p.id" [selected]="p.id === portfolioId()">
                        {{ p.name }}
                      </option>
                    }
                  </select>
                  <app-mode-stamp [live]="false" />
                </div>
                <span class="hint">{{
                  'Paper trades never reach a real broker account.' | t
                }}</span>
              </div>
              @for (line of notesFor(portfolioId()); track line) {
                <p class="book-note callout" data-tone="warn">{{ line }}</p>
              }
            }
          }
          <!-- May you buy what it can pick? Said before the follow (REQ-LEAD-COST-5). -->
          <app-buy-check
            [strategyId]="strategyId()"
            [portfolioId]="mode() === 'paper' ? portfolioId() || null : null"
          />
          <div class="actions">
            <button
              type="submit"
              class="btn btn-primary"
              [disabled]="!canFollow()"
              [attr.aria-busy]="busy()"
            >
              {{ busy() ? ('Following…' | t) : ('Follow' | t) }}
            </button>
            @if (!canStart()) {
              <app-permission-note permission="paper.manage" />
            }
          </div>
        </form>
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
    }
    .following,
    .follow {
      display: grid;
      gap: var(--space-4);
    }
    .follow {
      justify-items: start;
    }
    /* Helper lines: 13px, second ink, a readable measure. */
    .change-title {
      margin: 0;
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
      color: var(--ink);
    }
    .following .lead {
      color: var(--ink);
      font-size: var(--text-md);
    }
    .lead,
    .days,
    .author {
      max-width: 70ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .book-note {
      margin: var(--space-2) 0 0;
      max-width: 70ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .follows {
      display: grid;
      gap: var(--space-3);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .follows li + li {
      padding-top: var(--space-3);
      border-top: 1px solid var(--rule);
    }
    /* The modes: rows on a 2px ink rule with hairlines between. The picked
       row fills accent soft inside an accent hairline. */
    .modes {
      display: grid;
      width: 100%;
      margin: 0;
      padding: 0;
      border: 0;
      border-top: 2px solid var(--rule-strong);
    }
    .mode {
      display: flex;
      align-items: flex-start;
      gap: var(--space-2);
      min-height: var(--touch-min);
      padding: var(--space-3) var(--space-3) var(--space-3) var(--space-3);
      border-bottom: 1px solid var(--rule);
      box-shadow: inset 0 0 0 1px transparent;
      cursor: pointer;
      transition:
        background-color var(--dur-fast) var(--ease-out),
        box-shadow var(--dur-fast) var(--ease-out);
    }
    .mode:hover {
      background: var(--sunk);
    }
    .mode.picked {
      background: var(--accent-soft);
      box-shadow: inset 0 0 0 1px var(--accent-line);
    }
    .mode-pick {
      display: flex;
      flex: 1;
      align-items: flex-start;
      gap: var(--space-2);
      min-width: 0;
      min-height: var(--touch-min);
      cursor: pointer;
    }
    .mode input {
      flex: none;
      width: 16px;
      height: 16px;
      margin: 2px 0 0;
      accent-color: var(--accent);
    }
    .mode-text {
      display: grid;
      gap: var(--space-1);
    }
    .mode-text strong {
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .mode-text .muted {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .field {
      width: 100%;
    }
    .pick {
      display: flex;
      align-items: center;
      gap: var(--space-2);
    }
    .pick select {
      min-width: 0;
      flex: 1;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    @include bp.coarse {
      .mode input {
        width: 18px;
        height: 18px;
      }
    }
  `,
})
export class FollowPanel {
  readonly strategyId = input.required<string>();
  /** The name people read (the page's display name); defaults to one made from the id. */
  readonly strategyName = input<string | null>(null);
  /** Who made the strategy (the server's ``author``), or null when nobody is on record. */
  readonly author = input<string | null>(null);
  /** The current risk notice (REQ-QUAL-COMP-6). */
  protected readonly riskNotice = RISK_NOTICE;
  /** The strategy's status, to say that one not yet approved trades only once it is. */
  readonly status = input<StrategyStatus | null>(null);
  /** Trial days the approval check needs before approval, when known. */
  readonly trialDaysNeeded = input<number | null>(null);
  /** You followed it, or changed how you follow it. */
  readonly changed = output<void>();

  private readonly api = inject(SubscriptionsService);
  private readonly ctx = inject(PortfolioContextService);
  private readonly toasts = inject(ToastService);
  private readonly confirm = inject(ConfirmService);

  protected readonly modes = FOLLOW_MODES;
  protected readonly subs = resource({ loader: () => this.api.list() });
  /** What loaded last: a refresh that fails never takes it away (REQ-STRAT-STATE-6). */
  protected readonly shown = keepLoaded(this.subs);
  /** Nothing loaded yet, and it failed. */
  protected readonly loadError = computed(() => (this.shown() ? null : this.subs.error()));
  /** The list as shown, updated in place by the follow control's answers. */
  private readonly items = linkedSignal(() => this.shown() ?? []);
  /** The starting mode, the portfolios and who may follow: one rule with the guide. */
  protected readonly start = inject(FollowStart);
  protected readonly canStart = this.start.allowed;
  protected readonly onTrialRule = ON_TRIAL_RULE;
  protected readonly name = computed(
    () => this.strategyName()?.trim() || strategyDisplayName(this.strategyId()),
  );
  /** Your follows of this strategy, one per portfolio. */
  protected readonly mine = computed(() =>
    this.items().filter((s) => s.strategy_id === this.strategyId()),
  );
  /**
   * "You follow it in Default, Paper." One sentence per follow, joined, so
   * the portfolio and the mode are said before the controls (ux-ease flow 5).
   */
  protected readonly followLine = computed(() => {
    const parts = this.mine().map((s) =>
      s.portfolio_id
        ? t('in {name}, {mode}', {
            name: this.portfolioName(s.portfolio_id),
            mode: modeLabel(s.mode),
          })
        : t('for alerts'),
    );
    if (!parts.length) return '';
    const last = parts.pop()!;
    return parts.length
      ? t('You follow it {list}; and {last}.', { list: parts.join('; '), last })
      : t('You follow it {last}.', { last });
  });
  /** Some follow does more than send alerts (Paper and up). */
  protected readonly trades = computed(() => this.mine().some((s) => s.mode !== 'notify'));
  /**
   * The two day counts, said once (NB-13): trial days are for approval,
   * your own paper days are for how you may follow it.
   */
  protected readonly daysLine = computed(() => {
    const trial = this.trialDaysNeeded();
    const paper = this.mine().find((s) => s.mode === 'paper');
    if (!paper || this.status() === 'active' || !trial) return null;
    return (
      t('Approval needs {n} days on trial.', { n: trial }) +
      ' ' +
      t('Your {n} paper days only open Approve each trade and Automatic for you.', {
        n: paper.paper_days_required,
      })
    );
  });
  /** What your portfolios do differently with a rule strategy (REQ-FLOW-TEST-3). */
  private readonly notes = resource({
    params: () => ({ id: this.strategyId() }),
    loader: ({ params }) => this.api.notes(params.id),
  });
  /** Each step its author switched off, before a person follows it. */
  protected readonly offSteps = computed(() =>
    this.notes.hasValue() ? offText(this.notes.value().off) : null,
  );
  protected readonly portfolios = this.start.books;
  protected readonly mode = this.start.mode;
  protected readonly portfolioId = linkedSignal(() => this.start.book());
  protected readonly busy = signal(false);
  protected readonly canFollow = computed(
    () =>
      this.canStart() &&
      !this.busy() &&
      (this.mode() === 'notify' || !!this.portfolioId() || this.start.opensOne()),
  );

  constructor() {
    void this.ctx.load();
    // Someone or something else can change a follow: another device, a broker
    // fault, a strategy that is retired (REQ-QUAL-LIFT-5).
    liveReads('follows', () => [this.subs]);
    // Approval makes Default follow it on paper: read the follows again when
    // the strategy's status changes, so Follow never offers a follow that exists.
    let seen: StrategyStatus | null | undefined;
    effect(() => {
      const status = this.status();
      if (seen !== undefined && status !== seen) this.subs.reload();
      seen = status;
    });
  }

  protected readonly modeLabel = modeLabel;

  /** One sentence for each thing this portfolio does differently with the strategy. */
  protected notesFor(portfolioId: string | null | undefined): string[] {
    const n = this.notes.hasValue()
      ? this.notes.value().portfolios.find((x) => x.portfolio_id === portfolioId)
      : undefined;
    if (!n) return [];
    return [
      ...(n.own_exits_ignored
        ? [
            t(
              "This portfolio picks the sizes itself and ignores the strategy's own stops and sizing.",
            ),
          ]
        : []),
      ...(n.own_sizes_ignored
        ? [t('This portfolio sets the sizes, because it follows more than one strategy.')]
        : []),
      ...(n.shorts_not_allowed
        ? [
            t(
              'This portfolio does not allow short positions, so only the buying side of the pair trades.',
            ),
          ]
        : []),
      ...(n.scores_differ
        ? [
            t(
              'Its score is not on the same scale as the other strategies there, so which one trades can be down to the scale.',
            ),
          ]
        : []),
    ];
  }

  protected portfolioName(id: string): string {
    return this.ctx.options().find((p) => p.id === id)?.name ?? t('one of your portfolios');
  }

  protected replace(updated: SubscriptionView): void {
    this.items.update((list) => list.map((s) => (s.id === updated.id ? updated : s)));
    this.changed.emit();
  }

  /**
   * The very first follow says the risk notice again before it starts
   * (REQ-ACCT-REG-7). Any later one starts at once: the notice stays linked
   * in the form.
   */
  private confirmFirst(paper: boolean): Promise<boolean> {
    if (!this.shown() || this.items().length) return Promise.resolve(true);
    return this.confirm.confirm({
      title: t('Follow {name}?', { name: this.name() }),
      message: paper
        ? t('This is the first strategy you follow. It trades pretend money only.')
        : t('This is the first strategy you follow. It sends you alerts and trades nothing.'),
      points: RISK_POINTS,
      link: { label: t('Read the risk notice'), href: RISK_NOTICE },
      confirmLabel: t('Follow'),
    });
  }

  protected async follow(): Promise<void> {
    if (!this.canFollow()) return;
    const mode = this.mode();
    const paper = mode === 'paper';
    const name = this.name();
    let where: string | null = null;
    if (!(await this.confirmFirst(paper))) return;
    this.busy.set(true);
    try {
      let portfolio = this.portfolioId();
      if (paper) {
        // Paper with no portfolio yet: open one, as Get set up does (U-13).
        if (!portfolio) portfolio = await this.start.openPaperPortfolio();
        where = this.portfolioName(portfolio);
      }
      // Quiet: a refusal is said here in the panel's own words, never "Conflict".
      await this.api.subscribe(
        {
          strategy_id: this.strategyId(),
          mode,
          portfolio_id: paper ? portfolio : null,
        },
        true,
      );
      this.start.remember(mode);
      this.subs.reload();
      this.changed.emit();
      this.toasts.success(followedText(name, mode, where, this.status()));
    } catch (err) {
      const already = alreadyFollowing(err);
      if (already) {
        this.subs.reload();
        this.toasts.info(
          where
            ? t('{where} already follows this strategy, on {mode}.', {
                where,
                mode: modeLabel(already),
              })
            : t('You already follow this strategy, on {mode}.', { mode: modeLabel(already) }),
        );
      } else {
        this.toasts.error(errorMessage(err), err instanceof ApiError ? err.title : undefined);
      }
    } finally {
      this.busy.set(false);
    }
  }
}

/**
 * The mode of the follow that already exists, from the server's 409
 * ("... already follows <id> (paper, <sub id>): ..."), else null.
 */
export function alreadyFollowing(err: unknown): SubscriptionView['mode'] | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  // The raw detail: the console's message drops ids and may reword it.
  const detail = typeof err.problem['detail'] === 'string' ? err.problem['detail'] : err.message;
  const m = /already follows? .*?\((notify|paper|approve|auto),/.exec(detail);
  return m ? (m[1] as SubscriptionView['mode']) : null;
}
