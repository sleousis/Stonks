import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  effect,
  inject,
  input,
  numberAttribute,
  resource,
  signal,
} from '@angular/core';

import { RouterLink } from '@angular/router';

import { JournalService } from '../../api/journal.service';
import { ApiError, errorMessage } from '../../core/http/api-error';
import type { JournalTradeDetailView, JournalTradeView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { formatMoney, toneClass } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { DateTimePipe, DayPipe, MoneyPipe, QtyPipe } from '../../shared/format.pipes';
import { PrivateTextPipe } from '../../core/privacy/private-text.pipe';
import { WriteError } from '../../shared/ui/figure-notes';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { GrowText } from '../../shared/ui/grow-text';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import {
  excursionsNote,
  exitLabel,
  formatHolding,
  formatR,
  formatShare,
  parseLabels,
  planLabel,
  sleeveLabel,
  sourceLabel,
} from './journal-format';
import { ValueText } from '../../shared/ui/value-text';
import { KeyboardViewport } from '../assistant/shell/keyboard-viewport';
import { LabelPicks } from './label-picks';
import { JournalScreenshots } from './journal-screenshots';
import { JournalTradeChart } from './journal-trade-chart';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BookStamp } from '../../shared/ui/book-stamp';

type Plan = 'followed' | 'broke' | 'unsaid';

const PLANS: readonly SegmentOption<Plan>[] = [
  { value: 'followed', label: msg('Followed') },
  { value: 'broke', label: msg('Broke it') },
  { value: 'unsaid', label: msg('Not said') },
];

/** The first labels to pick from, until the person has some of their own. */
const FIRST_TAGS = [msg('breakout'), msg('earnings'), msg('news'), msg('trend')];
const FIRST_MISTAKES = [
  msg('late entry'),
  msg('sized too big'),
  msg('no stop'),
  msg('moved the stop'),
];
/** A list longer than this is slower to read than typing. */
const MAX_CHOICES = 30;

function choices(used: readonly string[], first: readonly string[]): string[] {
  return (used.length ? used : first.map((l) => t(l).toLowerCase())).slice(0, MAX_CHOICES);
}

const STOP_SOURCES: Record<string, string> = {
  order_plan: msg('the trade plan on the order'),
  protective_stop: msg('the protective stop placed after entry'),
};

/**
 * One trade: every leg with its excursions, R and exit efficiency, and the
 * review (tags, mistakes, playbook, whether you followed the plan, a note).
 * Saving the review needs `portfolio.manage`.
 */
@Component({
  selector: 'app-journal-trade-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    GrowText,
    LabelPicks,
    PrivateTextPipe,
    BookStamp,
    JournalScreenshots,
    JournalTradeChart,
    TranslatePipe,
    ValueText,
    PageHeader,
    PermissionNote,
    Segmented,
    RouterLink,
    EmptyState,
    ErrorState,
    LoadingState,
    MoneyPipe,
    QtyPipe,
    DateTimePipe,
    DayPipe,
    WriteError,
  ],
  styleUrl: './journal.scss',
  providers: [KeyboardViewport],
  template: `
    <app-page-header
      [title]="heading()"
      [description]="'A trade from entry to exit, and your review.' | t"
      backPath="/journal"
      [backLabel]="'Journal' | t"
    >
      <app-book-stamp stamp />
    </app-page-header>

    @if (missing()) {
      <app-empty-state
        [title]="'This trade is not in your journal' | t"
        [message]="'The link may be wrong, or the trade belongs to another portfolio.' | t"
      >
        <a class="btn" routerLink="/journal">{{ 'Open the journal' | t }}</a>
      </app-empty-state>
    } @else if (trade.error(); as err) {
      <app-error-state
        [title]="'Could not load this trade' | t"
        [error]="err"
        (retry)="trade.reload()"
      />
    } @else if (!trade.hasValue()) {
      <app-loading-state [label]="'Loading the trade' | t" [rows]="5" />
    } @else {
      @let t = trade.value();
      <div class="trade-layout">
        <section *appSection class="panel" aria-labelledby="legs-title">
          <div class="panel-head">
            <h2 id="legs-title">{{ 'Entry and exits' | t }}</h2>
            <span class="num" [class]="tone(t.pnl)">{{ money(t.pnl, t.legs[0].currency) }}</span>
          </div>
          <ul class="legs">
            @for (l of t.legs; track l.leg_id) {
              <li class="leg">
                <p class="leg-head">
                  <strong
                    ><span class="num">{{ l.quantity | qty }}</span> {{ t.ticker }}</strong
                  >
                  <span class="muted">{{ sleeve(t.sleeve, t.sleeve_name) }}, {{ t.side | t }}</span>
                  @if (source(t.source); as from) {
                    <span class="muted">{{ from }}</span>
                  }
                </p>
                <dl class="facts">
                  <div>
                    <dt>{{ 'Entered' | t }}</dt>
                    <dd class="num">
                      {{ l.entry_price | money: { currency: l.currency, price: true } }}
                      <span class="when">{{ l.entry_at | dateTime }}</span>
                    </dd>
                  </div>
                  <div>
                    <dt>
                      {{
                        !l.is_open
                          ? ('Exited' | t)
                          : l.mark_date
                            ? ('Last close' | t)
                            : ('Last price' | t)
                      }}
                    </dt>
                    <dd class="num">
                      {{ l.exit_price | money: { currency: l.currency, price: true } }}
                      @if (!l.is_open) {
                        <span class="when">{{ l.exit_at | dateTime }}</span>
                      } @else if (l.mark_date) {
                        <span class="when">{{ 'on {day}' | t: { day: (l.mark_date | day) } }}</span>
                      } @else {
                        <span class="when num-text">{{
                          'No close since this trade opened, last fill price shown' | t
                        }}</span>
                      }
                    </dd>
                  </div>
                  <div>
                    <dt>{{ 'Held' | t }}</dt>
                    <dd><app-value [text]="holding(l.holding_days)" /></dd>
                  </div>
                  <div>
                    <dt>{{ 'P&L' | t }}</dt>
                    <dd class="num" [class]="tone(l.pnl)">
                      {{ money(l.pnl, l.currency) }}
                      @if (l.fx_date) {
                        <span class="when">{{
                          '{amount} in your base currency, at the rate of {day}'
                            | t: { amount: baseAmount(l.pnl_base), day: (l.fx_date | day) }
                        }}</span>
                      }
                    </dd>
                  </div>
                  <div>
                    <dt>{{ 'R multiple' | t }}</dt>
                    <dd class="num"><app-value [text]="r(l.r_multiple)" /></dd>
                  </div>
                  <div>
                    <dt>{{ 'Worst move' | t }}</dt>
                    <dd class="num">{{ share(l.mae_pct, true) }}</dd>
                  </div>
                  <div>
                    <dt>{{ 'Best move' | t }}</dt>
                    <dd class="num">{{ share(l.mfe_pct, true) }}</dd>
                  </div>
                  <div>
                    <dt>{{ 'Exit efficiency' | t }}</dt>
                    <dd class="num">{{ share(l.exit_efficiency) }}</dd>
                  </div>
                  <div>
                    <dt>{{ 'Exit' | t }}</dt>
                    <dd>{{ exit(l) }}</dd>
                  </div>
                </dl>
                @if (l.premium_to_shares !== null && l.premium_to_shares !== undefined) {
                  <p class="muted">
                    {{
                      'This option became shares. Its premium of {amount} is in the price of those shares, so it has no P&L of its own.'
                        | t: { amount: money(l.premium_to_shares, l.currency) }
                    }}
                  </p>
                }
                @if (noMoves(l.excursions_missing, l.is_open); as why) {
                  <p class="muted">{{ why }}</p>
                }
                @if (l.stop_price !== null && l.stop_price !== undefined) {
                  <p class="muted">
                    {{
                      'First stop {stop}, from {source}. At risk: {risk}.'
                        | t
                          : {
                              stop: (l.stop_price | money: { currency: l.currency, price: true }),
                              source: stopSource(l.stop_source),
                              risk: (l.risk_amount | money: { currency: l.currency }),
                            }
                    }}
                  </p>
                } @else {
                  <p class="muted">
                    {{ 'No stop is known for this trade, so it has no R multiple.' | t }}
                  </p>
                }
              </li>
            }
          </ul>
        </section>

        <section *appSection class="panel review-panel" aria-labelledby="review-title">
          <div class="panel-head">
            <h2 id="review-title">{{ 'Review' | t }}</h2>
          </div>
          @if (canWrite()) {
            <form class="review" (submit)="$event.preventDefault(); save()">
              <div class="field">
                <label for="tags">{{ 'Tags' | t }}</label>
                <input
                  id="tags"
                  class="input"
                  aria-describedby="tags-hint"
                  [value]="tags()"
                  (input)="tags.set($any($event.target).value)"
                />
                <p id="tags-hint" class="hint">
                  {{ 'Separate with commas.' | t }}
                </p>
                <app-label-picks
                  [label]="'Pick tags' | t"
                  [options]="tagChoices()"
                  [(value)]="tags"
                />
              </div>
              <div class="field">
                <label for="mistakes">{{ 'Mistakes' | t }}</label>
                <input
                  id="mistakes"
                  class="input"
                  aria-describedby="mistakes-hint"
                  [value]="mistakes()"
                  (input)="mistakes.set($any($event.target).value)"
                />
                <p id="mistakes-hint" class="hint">
                  {{ 'Such as late entry or sized too big.' | t }}
                </p>
                <app-label-picks
                  [label]="'Pick mistakes' | t"
                  [options]="mistakeChoices()"
                  [(value)]="mistakes"
                />
              </div>
              <div class="field">
                <label for="playbook">{{ 'Playbook' | t }}</label>
                <select
                  id="playbook"
                  class="input"
                  [value]="playbook()"
                  (change)="playbook.set($any($event.target).value)"
                >
                  <option value="">{{ 'None' | t }}</option>
                  @if (playbooks.hasValue()) {
                    @for (p of playbooks.value(); track p.id) {
                      <option [value]="p.id" [selected]="p.id === playbook()">{{ p.name }}</option>
                    }
                  }
                </select>
              </div>
              @if (playbooks.error() || labels.error(); as err) {
                <app-error-state
                  [title]="'Could not load your playbooks and labels' | t"
                  [error]="err"
                  (retry)="reloadChoices()"
                />
              }
              <div class="field">
                <span class="label">{{ 'Did you follow your plan?' | t }}</span>
                <app-segmented
                  [label]="'Did you follow your plan?' | t"
                  [options]="plans"
                  [(value)]="plan"
                />
              </div>
              <div class="field">
                <label for="review-text">{{ 'What happened' | t }}</label>
                <textarea
                  id="review-text"
                  class="input"
                  rows="3"
                  maxlength="4000"
                  [appGrowText]="text()"
                  [value]="text()"
                  (input)="text.set($any($event.target).value)"
                ></textarea>
              </div>
              <!-- On a phone it stays in view, above the keyboard (REQ-BOOKS-PERF-2). -->
              <div class="save-bar">
                <!-- Keep the focus in the field while pressing: losing it brings the
                     bottom nav back and moves this button away from the finger. -->
                <button
                  type="submit"
                  class="btn btn-primary"
                  [disabled]="saving()"
                  (mousedown)="$event.preventDefault()"
                >
                  {{ 'Save review' | t }}
                </button>
              </div>
              <app-write-error [message]="failed()" />
            </form>
          } @else {
            <dl class="facts">
              <div>
                <dt>{{ 'Tags' | t }}</dt>
                <dd>{{ t.tags.join(', ') || ('None' | t) }}</dd>
              </div>
              <div>
                <dt>{{ 'Mistakes' | t }}</dt>
                <dd>{{ t.mistakes.join(', ') || ('None' | t) }}</dd>
              </div>
              <div>
                <dt>{{ 'Playbook' | t }}</dt>
                <dd>{{ t.playbook_name ?? ('None' | t) }}</dd>
              </div>
              <div>
                <dt>{{ 'Plan' | t }}</dt>
                <dd>{{ planText(t.followed_plan) }}</dd>
              </div>
            </dl>
            @if (t.review) {
              <p class="history-text">{{ t.review | privateText }}</p>
            }
            <app-permission-note permission="portfolio.manage" />
          }
          <!-- Each save is a version kept with who saved it (REQ-BOOKS-JRN-22). -->
          <details class="review-history" (toggle)="showHistory.set($any($event.target).open)">
            <summary>{{ 'Earlier versions' | t }}</summary>
            @if (history.error(); as err) {
              <app-error-state
                [title]="'Could not load the earlier versions.' | t"
                [error]="err"
                (retry)="history.reload()"
              />
            } @else if (history.hasValue()) {
              @if (history.value().length === 0) {
                <p class="muted">{{ 'This review has not been saved yet.' | t }}</p>
              } @else {
                <ol class="history">
                  @for (v of history.value(); track v.version) {
                    <li>
                      <p>
                        <strong>{{ 'Version {n}' | t: { n: v.version } }}</strong>
                        <span class="muted">
                          {{
                            'saved {when} by {who}'
                              | t: { when: (v.saved_at | dateTime), who: v.saved_by }
                          }}
                        </span>
                      </p>
                      <dl class="facts">
                        <div>
                          <dt>{{ 'Tags' | t }}</dt>
                          <dd>{{ v.tags.join(', ') || ('None' | t) }}</dd>
                        </div>
                        <div>
                          <dt>{{ 'Mistakes' | t }}</dt>
                          <dd>{{ v.mistakes.join(', ') || ('None' | t) }}</dd>
                        </div>
                        <div>
                          <dt>{{ 'Playbook' | t }}</dt>
                          <dd>{{ v.playbook_name ?? ('None' | t) }}</dd>
                        </div>
                        <div>
                          <dt>{{ 'Plan' | t }}</dt>
                          <dd>{{ planText(v.followed_plan) }}</dd>
                        </div>
                      </dl>
                      @if (v.review) {
                        <p class="history-text">{{ v.review | privateText }}</p>
                      }
                    </li>
                  }
                </ol>
              }
            } @else if (showHistory()) {
              <app-loading-state [label]="'Loading the earlier versions' | t" [rows]="2" />
            }
          </details>
        </section>
      </div>
      <app-journal-trade-chart [trade]="t" />
      <app-journal-screenshots [tradeId]="tradeId()" />
    }
  `,
})
export class JournalTradePage {
  /** From the route `/journal/trades/:tradeId`. */
  readonly tradeId = input.required({ transform: numberAttribute });

  private readonly journal = inject(JournalService);
  private readonly toasts = inject(ToastService);
  private readonly ctx = inject(PortfolioContextService);
  private readonly session = inject(SessionService);

  protected readonly plans = PLANS;
  protected readonly canWrite = computed(() => this.session.can('portfolio.manage'));
  protected readonly tags = signal('');
  protected readonly mistakes = signal('');
  protected readonly playbook = signal('');
  readonly plan = signal<Plan>('unsaid');
  protected readonly text = signal('');
  protected readonly saving = signal(false);
  /** Why the last save failed, under the button. What was typed stays (REQ-BOOKS-ST-5). */
  protected readonly failed = signal<string | null>(null);

  protected readonly trade = resource({
    // A link with no number in it never asks the API (it would answer 422).
    params: () =>
      Number.isFinite(this.tradeId())
        ? { id: this.tradeId(), portfolio: this.ctx.selectedId() }
        : undefined,
    loader: ({ params }) => this.journal.trade(params.id),
  });
  protected readonly playbooks = resource({ loader: () => this.journal.playbooks() });
  /** The review's saved versions, loaded when "Earlier versions" opens. */
  protected readonly showHistory = signal(false);
  protected readonly history = resource({
    params: () =>
      this.showHistory() && Number.isFinite(this.tradeId())
        ? { id: this.tradeId(), portfolio: this.ctx.selectedId() }
        : undefined,
    loader: ({ params }) => this.journal.reviewHistory(params.id),
  });
  protected readonly labels = resource({
    params: () => ({ portfolio: this.ctx.selectedId() }),
    loader: () => this.journal.labels(),
  });

  protected readonly tagChoices = computed(() =>
    this.labels.hasValue() ? choices(this.labels.value().tags, FIRST_TAGS) : [],
  );
  protected readonly mistakeChoices = computed(() =>
    this.labels.hasValue() ? choices(this.labels.value().mistakes, FIRST_MISTAKES) : [],
  );

  /** No such trade: a bad link, or one the API does not know (404, or 422 for a bad id). */
  protected readonly missing = computed(() => {
    if (!Number.isFinite(this.tradeId())) return true;
    const err = this.trade.error();
    return err instanceof ApiError && (err.status === 404 || err.status === 422);
  });

  protected readonly heading = computed(() => {
    if (!this.trade.hasValue()) return t('Trade');
    const trade = this.trade.value();
    return trade.side === 'short'
      ? t('Short {ticker}', { ticker: trade.ticker })
      : t('Long {ticker}', { ticker: trade.ticker });
  });

  constructor() {
    // Where the phone's keyboard ends, for the save bar (`--kb-inset`).
    inject(KeyboardViewport).attach(inject<ElementRef<HTMLElement>>(ElementRef).nativeElement);
    // Fill the form from the stored review each time the trade loads.
    effect(() => {
      if (!this.trade.hasValue()) return;
      this.fill(this.trade.value());
    });
  }

  protected reloadChoices(): void {
    if (this.playbooks.error()) this.playbooks.reload();
    if (this.labels.error()) this.labels.reload();
  }

  private fill(t: JournalTradeDetailView): void {
    this.tags.set(t.tags.join(', '));
    this.mistakes.set(t.mistakes.join(', '));
    this.playbook.set(t.playbook_id ?? '');
    this.plan.set(
      t.followed_plan === true ? 'followed' : t.followed_plan === false ? 'broke' : 'unsaid',
    );
    this.text.set(t.review ?? '');
  }

  protected async save(): Promise<void> {
    if (this.saving()) return;
    this.failed.set(null);
    this.saving.set(true);
    const plan = this.plan();
    try {
      await this.journal.review(this.tradeId(), {
        tags: parseLabels(this.tags()),
        mistakes: parseLabels(this.mistakes()),
        playbook_id: this.playbook() || null,
        followed_plan: plan === 'unsaid' ? null : plan === 'followed',
        review: this.text().trim() || null,
      });
      this.toasts.success(t('Saved the review.'));
      this.trade.reload();
      this.labels.reload();
      this.history.reload();
    } catch (err) {
      this.failed.set(errorMessage(err));
    } finally {
      this.saving.set(false);
    }
  }

  protected planText(followed: boolean | null | undefined): string {
    return planLabel(followed);
  }

  /** A leg's result in the portfolio's base currency. */
  protected baseAmount(value: number | null | undefined): string {
    const currency = this.ctx.current()?.base_currency;
    return formatMoney(value, { currency, signed: true });
  }
  protected money(value: number, currency: string): string {
    return formatMoney(value, { currency, signed: true });
  }

  protected tone(value: number): string {
    return toneClass(value);
  }

  protected r(value: number | null | undefined): string {
    return formatR(value);
  }

  protected share(value: number | null | undefined, signed = false): string {
    return formatShare(value, signed);
  }

  protected holding(days: number): string {
    return formatHolding(days);
  }

  protected exit(l: JournalTradeView): string {
    return exitLabel(l.exit_trigger, l.is_open);
  }

  protected sleeve(s: string, name?: string | null): string {
    return sleeveLabel(s, name);
  }

  protected source(source: string | null | undefined): string | null {
    return sourceLabel(source);
  }

  protected noMoves(reason: string | null | undefined, isOpen: boolean): string | null {
    return excursionsNote(reason, isOpen);
  }

  protected stopSource(source: string | null | undefined): string {
    return t((source && STOP_SOURCES[source]) || 'a stop on record');
  }
}
