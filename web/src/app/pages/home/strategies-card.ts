import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { SubscriptionView } from '../../api/subscriptions.service';
import { SessionService } from '../../core/auth/session.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { FollowControl } from '../../shared/follow/follow-control';
import { isGatedMode, lockedModesLine } from '../../shared/follow/follow-rules';
import { modeLabel } from '../../shared/governance-labels';
import { Disclaimer } from '../../shared/ui/disclaimer';
import { rowStrategyName, strategyDisplayName } from '../../shared/strategy-names';
import { quotable } from '../../shared/strategy-figures';
import { StrategyReturn } from '../../shared/ui/figures-note';
import { HelpTip } from '../../shared/ui/help-tip';
import { Sheet } from '../../shared/ui/sheet';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { whenNear } from '../../shared/when-near';
import { HomeStore, type PaperRecord } from './home-store';
import { Sparkline } from '../../shared/chart/sparkline';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

interface Row {
  sub: SubscriptionView;
  name: string;
  /** How it is followed, in words ("Paper", "Alerts only, paused"). */
  mode: string;
  /** The portfolio it trades, when the follows sit in more than one. */
  portfolio: string | null;
  /** Its trial result so far with its label, or null without a record. */
  record: PaperRecord | null;
  points: readonly number[];
}

/**
 * Strategies I follow: one read-only row per strategy (F42): its name, how
 * it is followed in words, its paper return and the last 30 days as a small
 * line, and Change. Change opens `<app-follow-control>` (M8) in a sheet, the
 * same control as the strategy page: the on and off switch, the follow modes
 * and why the gated modes are closed. Turning a gated mode on asks for a
 * fresh code and a ticket there. Paper days are said once, on the portfolio
 * overview (F41); the unlock rule once under the list.
 */
@Component({
  selector: 'app-strategies-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    RouterLink,
    StatusPill,
    HelpTip,
    FollowControl,
    LoadingState,
    EmptyState,
    ErrorState,
    PermissionNote,
    Sparkline,
    StrategyReturn,
    Sheet,
    Disclaimer,
  ],
  template: `
    <section class="page-section" aria-labelledby="home-strategies">
      <header class="section-head">
        <h2 id="home-strategies">
          {{ 'Strategies I follow' | t }}
          @if (rows().length) {
            <span class="count num">{{ rows().length }}</span>
          }
        </h2>
        @if (!viewer()) {
          <a routerLink="/strategies" class="text-link">{{ 'Follow a strategy' | t }}</a>
        }
      </header>
      @if (store.subs.error(); as err) {
        <div class="section-body">
          <app-error-state
            [title]="'Could not load your strategies' | t"
            [error]="err"
            (retry)="store.subs.reload()"
          />
        </div>
      } @else if (!store.subs.hasValue()) {
        <div class="section-body">
          <app-loading-state [label]="'Loading your strategies' | t" [rows]="3" />
        </div>
      } @else if (rows().length === 0 && viewer()) {
        <div class="section-body">
          <app-empty-state
            [title]="'No strategies followed' | t"
            [message]="'As a viewer you can read every strategy, but you do not follow one.' | t"
          >
            <a routerLink="/strategies" class="btn">{{ 'See strategies' | t }}</a>
          </app-empty-state>
        </div>
      } @else if (rows().length === 0) {
        <div class="section-body">
          <app-empty-state
            [title]="'You follow no strategies yet' | t"
            [message]="
              'Open a strategy and press Follow to get its signals here, or trade it on paper.' | t
            "
          >
            <a routerLink="/strategies" class="btn btn-primary">{{ 'Follow a strategy' | t }}</a>
          </app-empty-state>
        </div>
      } @else {
        <ul class="list">
          @for (row of rows(); track row.sub.id) {
            <!-- A read-only row: how it is followed, its return, and Change (F42). -->
            <li class="row">
              <span class="who">
                <a class="strategy" [routerLink]="['/strategies', row.sub.strategy_id]">{{
                  row.name
                }}</a>
                <span class="meta">
                  @if (row.sub.strategy_status !== 'active') {
                    <app-status-pill [status]="row.sub.strategy_status" />
                  }
                  <span class="mode" [class.off]="!row.sub.enabled">{{ row.mode }}</span>
                  @if (row.portfolio) {
                    <span class="where">{{
                      'In {portfolio}' | t: { portfolio: row.portfolio }
                    }}</span>
                  }
                  @if (row.sub.newer_version) {
                    <a
                      class="text-link newer"
                      [routerLink]="['/strategies', row.sub.strategy_id]"
                      fragment="follow-title"
                      >{{ 'Newer version' | t
                      }}<span class="visually-hidden">
                        {{ 'of {name}' | t: { name: row.name } }}</span
                      ></a
                    >
                  }
                </span>
              </span>
              @if (row.points.length > 1) {
                <app-sparkline class="spark" [values]="row.points" />
              }
              @if (row.record; as r) {
                <span class="ret"
                  ><span class="visually-hidden">{{ 'Trial return' | t }} </span
                  ><app-strategy-return [value]="r.cumulativeReturn" [figures]="r.figures"
                /></span>
              }
              <button
                type="button"
                class="btn btn-ghost btn-compact change"
                (click)="editing.set(row.sub.id)"
              >
                {{ 'Change' | t
                }}<span class="visually-hidden">
                  {{ 'how you follow {name}' | t: { name: row.name } }}</span
                >
              </button>
            </li>
          }
        </ul>
        <div class="foot">
          @if (hasReturns()) {
            <app-disclaimer kind="paper" />
          }
          @if (rule(); as r) {
            <p class="rule">{{ r }} <app-help-tip term="Paper" /></p>
          } @else {
            <p class="rule">{{ 'Paper trades your paper portfolio. No real money moves.' | t }}</p>
          }
          <app-permission-note permission="portfolio.manage" />
        </div>
      }
    </section>

    <!-- The follow editor opens on Change: the same control as the strategy page. -->
    <app-sheet [open]="!!editingRow()" labelledBy="follow-edit-title" (dismiss)="editing.set(null)">
      @if (editingRow(); as row) {
        <div class="sheet-form">
          <h2 id="follow-edit-title">{{ 'Follow {name}' | t: { name: row.name } }}</h2>
          <app-follow-control
            [sub]="row.sub"
            [strategyName]="row.name"
            (changed)="store.replaceFollow($event)"
          />
          <div class="sheet-actions">
            <button type="button" class="btn btn-primary" (click)="editing.set(null)">
              {{ 'Done' | t }}
            </button>
          </div>
        </div>
      }
    </app-sheet>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .list {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    /* One strategy per row, a hairline between. */
    li {
      padding: var(--space-4) 0;
      border-bottom: 1px solid var(--rule);
    }
    /* The head of each row: name and meta, the 30-day line, the return. */
    .who {
      display: grid;
      flex: 1 1 12rem;
      gap: 2px;
      min-width: 0;
    }
    .strategy {
      align-self: start;
      min-height: 24px;
      color: var(--ink);
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
      text-decoration: none;
    }
    .strategy:hover,
    .strategy:focus-visible {
      text-decoration: underline;
    }
    /* Touch: the name is the only way into the strategy, so its hit area grows
       to 44px while the row keeps its height (padding out, margin back in). */
    @include bp.coarse {
      .strategy {
        position: relative;
        padding-block: var(--space-3);
        margin-block: calc(-1 * var(--space-3));
      }
    }
    @include bp.phone {
      .strategy {
        position: relative;
        padding-block: var(--space-3);
        margin-block: calc(-1 * var(--space-3));
      }
    }
    .meta {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .where {
      color: var(--muted);
      font-size: var(--text-sm);
      font-weight: var(--weight-regular);
    }
    .newer {
      font-size: var(--text-sm);
    }
    .spark {
      flex: none;
    }
    .ret {
      flex: none;
      min-width: 5rem;
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
      text-align: right;
    }
    /* One row per strategy: name and how it is followed, the 30-day line,
       the return, then Change. */
    .row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-5);
    }
    .mode {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .mode.off {
      color: var(--muted);
    }
    .change {
      flex: none;
    }
    .foot {
      display: grid;
      gap: var(--space-2);
      padding-top: var(--space-3);
    }
    .rule {
      max-width: 68ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    /* Phones: the name, the return and Change on one line, the 30-day line under. */
    @include bp.phone {
      .row {
        column-gap: var(--space-3);
      }
      .who {
        flex: 1 1 0;
      }
      .ret {
        order: 2;
        min-width: 0;
        font-size: var(--text-lead);
      }
      .change {
        order: 3;
      }
      .spark {
        order: 4;
        flex-basis: 100%;
      }
    }
  `,
})
export class StrategiesCard {
  protected readonly store = inject(HomeStore);
  private readonly portfolios = inject(PortfolioContextService);
  private readonly session = inject(SessionService);
  /** Viewers see everything and change nothing: nothing to follow (flow 1). */
  /** Read only: cannot follow (a credential without the paper scope). */
  protected readonly viewer = computed(
    () => this.session.role() !== null && !this.session.can('paper.manage'),
  );
  /** The follow whose editor is open, by id. */
  protected readonly editing = signal<string | null>(null);
  protected readonly editingRow = computed(
    () => this.rows().find((r) => r.sub.id === this.editing()) ?? null,
  );

  constructor() {
    this.store.need('follows');
    // One read per followed strategy, and a phone starts well above them.
    whenNear(() => this.store.need('paper'));
  }

  /** A return shows on some row: say that it is simulated (REQ-QUAL-COMP-2). */
  protected readonly hasReturns = computed(() =>
    this.rows().some((r) => r.record?.cumulativeReturn != null && quotable(r.record.figures)),
  );
  protected readonly rows = computed<Row[]>(() => {
    const books = this.portfolios.options();
    const follows = this.store.follows();
    const paper = this.store.paper.hasValue() ? this.store.paper.value() : null;
    const several = new Set(follows.map((s) => s.portfolio_id)).size > 1;
    return follows.map((sub) => {
      const record = paper?.get(sub.strategy_id) ?? null;
      return {
        sub,
        name: rowStrategyName(sub) ?? strategyDisplayName(sub.strategy_id),
        portfolio: several ? (books.find((p) => p.id === sub.portfolio_id)?.name ?? null) : null,
        record,
        points: record?.points ?? [],
        mode: sub.enabled
          ? modeLabel(sub.mode)
          : t('{mode}, paused', { mode: modeLabel(sub.mode) }),
      };
    });
  });

  /** The unlock line once, for the follows whose gated modes are still closed (M8, FR-03). */
  protected readonly rule = computed(() => {
    for (const s of this.store.follows()) {
      const line = isGatedMode(s.mode) ? null : lockedModesLine(s);
      if (line) return line;
    }
    return null;
  });
}
