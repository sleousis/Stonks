import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  computed,
  inject,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { type PortfolioRef, PortfoliosService } from '../../api/portfolios.service';
import { atBroker } from '../../shared/live-stages';
import { OPEN_PAPER_PORTFOLIO, changePortfolioPermission } from '../../core/auth/paper-access';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, formatMoney } from '../../core/format/format';
import { DataTable, TableCell } from '../../shared/ui/data-table/data-table';
import { DetailGroups, RowDetail } from '../../shared/ui/data-table/row-detail';
import { IntradaySheet } from './intraday-sheet';
import { PORTFOLIO_COLUMNS, portfolioDetail } from './portfolio-columns';
import { PortfolioLimitsSheet } from './portfolio-limits-sheet';
import { ShareSheet } from './share-sheet';
import { TradingScopeSheet } from './trading-scope-sheet';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { BrokerSyncNote } from '../../shared/ui/broker-sync-note';
import { PermissionNote } from '../../shared/ui/permission-note';
import { Sheet } from '../../shared/ui/sheet';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';

const NAME_MAX = 80;

type BookStatus = PortfolioRef['status'];

/** The words of each status change: the row button, its sheet and the toast. */
const STATUS_ACTIONS: Record<
  BookStatus,
  { button: string; label: string; title: string; message: string; done: string }
> = {
  paused: {
    button: msg('Pause'),
    label: msg('Pause {name}'),
    title: msg('Pause {name}?'),
    message: msg(
      'It places no new orders until you resume it. Holdings stay and are still valued, and orders already at a broker stay open until you cancel them. A buy sent in parts is cancelled. Strategies that trade it for you stop and wait for you.',
    ),
    done: msg('Paused {name}. It places no orders until you resume it.'),
  },
  active: {
    button: msg('Resume'),
    label: msg('Resume {name}'),
    title: msg('Resume {name}?'),
    message: msg(
      'It trades again from the next run. Strategies that were stopped stay stopped until you turn each one back on.',
    ),
    done: msg('Resumed {name}. It trades again from the next run.'),
  },
  archived: {
    button: msg('Archive'),
    label: msg('Archive {name}'),
    title: msg('Archive {name}?'),
    message: msg(
      'It places no orders and nothing about it can change until you resume it. Its history stays.',
    ),
    done: msg('Archived {name}. Resume it to use it again.'),
  },
};

/** Where a portfolio can go from where it is. */
const STATUS_MOVES: Record<BookStatus, BookStatus[]> = {
  active: ['paused', 'archived'],
  paused: ['active', 'archived'],
  archived: ['active'],
};

/**
 * Portfolio > Portfolios: your portfolios with their PAPER or LIVE stamp and
 * headline figures (value, day, return, cash, holdings, strategies followed),
 * Rename, pause, resume or archive, what it may trade, its own limits, who
 * may read its approvals and the real-money settings in each row's detail, and a form that
 * opens a new paper portfolio. The list is the portfolio context's
 * (the same one the picker shows), read again after each change.
 */
@Component({
  selector: 'app-portfolios-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    RouterLink,
    DataTable,
    TableCell,
    RowDetail,
    DetailGroups,
    BrokerSyncNote,
    ModeStamp,
    PermissionNote,
    Sheet,
    ShareSheet,
    TradingScopeSheet,
    IntradaySheet,
    PortfolioLimitsSheet,
    EmptyState,
    ErrorState,
    LoadingState,
    StatusPill,
  ],
  template: `
    <section class="page-section" aria-labelledby="portfolios-title">
      <div class="section-head">
        <h2 id="portfolios-title">
          {{ 'Your portfolios' | t }}
          @if (ctx.state() === 'ready') {
            <span class="count num">{{ books().length }}</span>
          }
        </h2>
      </div>
      @if (ctx.state() === 'failed') {
        <app-error-state
          [title]="'Could not load your portfolios' | t"
          [error]="loadError()"
          (retry)="reload()"
        />
      } @else if (ctx.state() === 'idle' || ctx.state() === 'loading') {
        <app-loading-state [label]="'Loading your portfolios' | t" [rows]="2" />
      } @else {
        @if (books().length === 0) {
          <app-empty-state
            compact
            [title]="'No portfolio yet' | t"
            [message]="
              'A portfolio holds the money strategies trade. Start with practice money, then follow a strategy on it.'
                | t
            "
          >
            <button
              type="button"
              class="btn btn-primary"
              [disabled]="!canOpen()"
              (click)="startNew()"
            >
              {{ 'Open a paper portfolio' | t }}
            </button>
          </app-empty-state>
        } @else {
          <app-data-table
            urlKey="portfolios"
            [caption]="'Your portfolios: value, day change and return' | t"
            [rows]="books()"
            [columns]="columns"
            [rowKey]="key"
            [pageSize]="0"
          >
            <ng-template appCell="name" [appCellOf]="books()" let-p>
              <span class="name-cell">
                <app-mode-stamp size="sm" [live]="p.trading === 'live'" [stage]="p.live_stage" />
                <span class="name">{{ p.name }}</span>
                @if (p.is_default) {
                  <span class="tag">{{ 'Default' | t }}</span>
                }
                @if (p.broker_sync?.state === 'stale' || p.broker_sync?.state === 'error') {
                  <app-status-pill
                    [status]="p.broker_sync.state === 'error' ? 'error' : 'warn'"
                    [label]="
                      p.broker_sync.state === 'error'
                        ? ('Broker sync failed' | t)
                        : ('Broker figures out of date' | t)
                    "
                  />
                }
                @if (p.status === 'paused') {
                  <span class="tag">{{ 'Paused' | t }}</span>
                } @else if (p.status === 'archived') {
                  <span class="tag">{{ 'In the archive' | t }}</span>
                }
              </span>
            </ng-template>
            <ng-template appCell="value" [appCellOf]="books()" let-p>
              <!-- Brass only where the money is real (DESIGN.md). -->
              <span class="num" [class.brass]="p.trading === 'live'">{{ money(p.value, p) }}</span>
              @if (oldPrices(p); as day) {
                <!-- REQ-DATA-LOSS-4: a value on an old price says which day's. -->
                <span class="old-prices num-text">{{ 'Prices from {day}' | t: { day } }}</span>
              }
            </ng-template>
            <ng-template appRowDetail [appRowDetailOf]="books()" let-p>
              <app-broker-sync-note [sync]="p.broker_sync" (synced)="reload()" />
              <app-detail-groups [groups]="detail(p)" />
              <div class="book-actions">
                @if (atBroker(p)) {
                  <a
                    class="btn btn-compact"
                    routerLink="/going-live"
                    [queryParams]="{ portfolio: p.id }"
                    [attr.aria-label]="'Real-money settings of {name}' | t: { name: p.name }"
                    >{{ 'Real-money settings' | t }}</a
                  >
                }
                <a
                  class="btn btn-compact"
                  routerLink="/insights"
                  [queryParams]="{ portfolio: p.id }"
                  [attr.aria-label]="'Overview of {name}' | t: { name: p.name }"
                  >{{ 'Overview' | t }}</a
                >
                <button
                  type="button"
                  class="btn btn-ghost btn-compact"
                  [disabled]="!canChange(p) || p.status === 'archived'"
                  [attr.aria-label]="'Rename {name}' | t: { name: p.name }"
                  (click)="openRename(p)"
                >
                  {{ 'Rename' | t }}
                </button>
                @for (to of statusMoves(p); track to) {
                  <button
                    type="button"
                    class="btn btn-ghost btn-compact"
                    [disabled]="!canChange(p)"
                    [attr.aria-label]="statusAction(to).label | t: { name: p.name }"
                    (click)="openStatus(p, to)"
                  >
                    {{ statusAction(to).button | t }}
                  </button>
                }
                <button
                  type="button"
                  class="btn btn-ghost btn-compact"
                  [disabled]="!canChange(p) || p.status === 'archived'"
                  [attr.aria-label]="'What it may trade: {name}' | t: { name: p.name }"
                  (click)="scopeSheet.open(p)"
                >
                  {{ 'What it may trade' | t }}
                </button>
                @if (!atBroker(p)) {
                  <button
                    type="button"
                    class="btn btn-ghost btn-compact"
                    [disabled]="!canOpen()"
                    [attr.aria-label]="'Trade during the day: {name}' | t: { name: p.name }"
                    (click)="intradaySheet.open(p)"
                  >
                    {{ 'Trade during the day' | t }}
                  </button>
                }
                <button
                  type="button"
                  class="btn btn-ghost btn-compact"
                  [disabled]="!canChange(p) || p.status === 'archived'"
                  [attr.aria-label]="'Limits of {name}' | t: { name: p.name }"
                  (click)="limitsSheet.open(p)"
                >
                  {{ 'Limits' | t }}
                </button>
                <button
                  type="button"
                  class="btn btn-ghost btn-compact"
                  [disabled]="!canChange(p)"
                  [attr.aria-label]="'Share approvals of {name}' | t: { name: p.name }"
                  (click)="shareSheet.open(p)"
                >
                  {{ 'Share approvals' | t }}
                </button>
              </div>
              <app-permission-note [permission]="changePermission(p)" />
            </ng-template>
          </app-data-table>
        }

        <form
          class="new"
          aria-labelledby="new-portfolio-title"
          (submit)="$event.preventDefault(); create()"
          novalidate
        >
          <div class="new-text">
            <h3 id="new-portfolio-title">{{ 'New paper portfolio' | t }}</h3>
            <p class="muted">
              {{ 'Practice money only. Follow a strategy on it to trade it.' | t }}
            </p>
          </div>
          <div class="new-fields">
            <div class="field">
              <label for="new-portfolio-name">{{ 'Name' | t }}</label>
              <input
                #newNameInput
                id="new-portfolio-name"
                class="input"
                autocomplete="off"
                [attr.maxlength]="nameMax"
                [disabled]="!canOpen()"
                [attr.aria-invalid]="nameError() ? true : null"
                [attr.aria-describedby]="nameError() ? 'new-portfolio-name-error' : null"
                [value]="newName()"
                (input)="newName.set($any($event.target).value)"
              />
              @if (nameError(); as e) {
                <span id="new-portfolio-name-error" class="error">{{ e }}</span>
              }
            </div>
            <div class="field">
              <label for="new-portfolio-cash">{{ 'Starting cash (optional)' | t }}</label>
              <input
                id="new-portfolio-cash"
                class="input num"
                type="number"
                inputmode="decimal"
                min="1"
                [attr.aria-invalid]="cashError() ? true : null"
                [attr.aria-describedby]="
                  cashError() ? 'new-portfolio-cash-error' : 'new-portfolio-cash-hint'
                "
                [disabled]="!canOpen()"
                [value]="newCash()"
                (input)="newCash.set($any($event.target).value)"
              />
              @if (cashError(); as e) {
                <span id="new-portfolio-cash-error" class="error">{{ e }}</span>
              } @else {
                <span id="new-portfolio-cash-hint" class="hint">{{
                  'Empty uses the usual starting amount.' | t
                }}</span>
              }
            </div>
            <div class="actions">
              <button
                type="submit"
                class="btn btn-primary"
                [disabled]="!canOpen() || busy()"
                [attr.aria-busy]="busy()"
              >
                {{ busy() ? ('Opening…' | t) : ('Open portfolio' | t) }}
              </button>
              <app-permission-note permission="paper.manage" />
            </div>
          </div>
        </form>
      }
    </section>

    <app-trading-scope-sheet #scopeSheet />
    <app-intraday-sheet #intradaySheet (changed)="intradayChanged.emit()" />
    <app-portfolio-limits-sheet #limitsSheet />
    <app-share-sheet #shareSheet />
    <app-sheet
      [open]="!!renaming()"
      labelledBy="rename-title"
      describedBy="rename-message"
      (dismiss)="closeRename()"
    >
      @if (renaming(); as p) {
        <form
          id="rename-portfolio-form"
          class="sheet-form"
          (submit)="$event.preventDefault(); rename()"
          novalidate
        >
          <h2 id="rename-title">{{ 'Rename {name}?' | t: { name: p.name } }}</h2>
          <p id="rename-message" class="sheet-message">{{ 'Only the name changes.' | t }}</p>
          <div class="field">
            <label for="rename-portfolio">{{ 'New name' | t }}</label>
            <input
              id="rename-portfolio"
              class="input"
              autocomplete="off"
              [attr.maxlength]="nameMax"
              [value]="renameTo()"
              (input)="renameTo.set($any($event.target).value)"
            />
          </div>
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="closeRename()">{{ 'Cancel' | t }}</button>
            <button type="submit" class="btn btn-primary" [disabled]="!canRename()">
              {{ 'Rename' | t }}
            </button>
          </div>
        </form>
      }
    </app-sheet>
    <app-sheet
      [open]="!!statusChange()"
      labelledBy="status-title"
      describedBy="status-message"
      (dismiss)="closeStatus()"
    >
      @if (statusChange(); as c) {
        <form
          id="portfolio-status-form"
          class="sheet-form"
          (submit)="$event.preventDefault(); setStatus()"
          novalidate
        >
          <h2 id="status-title">{{ statusAction(c.to).title | t: { name: c.p.name } }}</h2>
          <p id="status-message" class="sheet-message">{{ statusAction(c.to).message | t }}</p>
          <div class="field">
            <label for="portfolio-status-reason">{{ 'Why' | t }}</label>
            <input
              id="portfolio-status-reason"
              class="input"
              autocomplete="off"
              maxlength="500"
              aria-describedby="portfolio-status-reason-hint"
              [value]="statusReason()"
              (input)="statusReason.set($any($event.target).value)"
            />
            <span id="portfolio-status-reason-hint" class="hint">{{
              'Kept in your activity history.' | t
            }}</span>
          </div>
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="closeStatus()">{{ 'Cancel' | t }}</button>
            <button
              type="submit"
              class="btn btn-primary"
              [disabled]="!canSetStatus()"
              [attr.aria-busy]="busy()"
            >
              {{ statusAction(c.to).button | t }}
            </button>
          </div>
        </form>
      }
    </app-sheet>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
    }
    .old-prices {
      display: block;
      color: var(--text-muted);
      font-size: var(--text-xs);
      overflow-wrap: anywhere;
    }
    .name-cell {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-2);
      min-width: 0;
    }
    .name {
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    /* "Default" once, as an outlined tag on its own row (not a column). */
    .tag {
      display: inline-flex;
      align-items: center;
      height: 22px;
      padding: 0 var(--space-2);
      border: 1px solid var(--rule-strong, var(--rule));
      border-radius: var(--r-tag, 4px);
      color: var(--ink-2);
      font-size: var(--text-xs);
      font-weight: var(--weight-medium);
    }
    .book-actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      margin-top: var(--space-3);
    }
    /* The new portfolio: what it is on the left, the fields on the right. */
    .new {
      display: grid;
      gap: var(--space-4) var(--space-8);
      padding: var(--space-5) 0 0;
    }
    @include bp.from-tablet {
      /* Side by side while there is room: the assistant can stand beside the
         page and take a part of it (CHAT-PHONE-16). */
      .new {
        display: flex;
        flex-wrap: wrap;
      }
      .new-text {
        flex: 0 1 15rem;
      }
      .new-fields {
        flex: 1 1 20rem;
      }
    }
    .new-text h3 {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    .new-text p {
      margin-top: 2px;
      font-size: var(--text-sm);
    }
    /* Same 40rem form column as the password and token forms above and below. */
    .new-fields {
      display: grid;
      gap: var(--space-4);
      align-items: start;
      max-width: 40rem;
    }
    @include bp.from-tablet {
      .new-fields {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      grid-column: 1 / -1;
    }
  `,
})
export class PortfoliosPanel {
  private readonly api = inject(PortfoliosService);
  /** The one list of your portfolios (UX-69): the picker and this panel share it. */
  protected readonly ctx = inject(PortfolioContextService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  protected readonly nameMax = NAME_MAX;
  protected readonly columns = PORTFOLIO_COLUMNS;
  protected readonly detail = portfolioDetail;
  protected readonly key = (p: PortfolioRef) => p.id;
  protected readonly money = (value: number | null | undefined, p: PortfolioRef) =>
    formatMoney(value, { currency: p.base_currency });
  /** The day of the oldest price behind a value, once it is old. */
  protected readonly oldPrices = (p: PortfolioRef) =>
    p.stale && p.prices_from ? formatDate(p.prices_from) : null;
  protected readonly atBroker = atBroker;
  protected readonly books = this.ctx.options;
  protected readonly loadError = computed(
    () => new Error(t('Check your connection and try again. It also tries again on its own.')),
  );
  /** Open a paper portfolio: everyone who signed up may (U-02). */
  protected readonly canOpen = computed(() => this.session.can(OPEN_PAPER_PORTFOLIO));
  /** A paper portfolio is its owner's to change; a broker's needs the Trader role. */
  protected readonly changePermission = changePortfolioPermission;
  protected readonly canChange = (p: PortfolioRef) =>
    this.session.can(changePortfolioPermission(p));
  /** Trading during the day was set up, changed or turned off. */
  readonly intradayChanged = output<void>();

  protected readonly newName = signal('');
  protected readonly newCash = signal('');
  protected readonly nameError = signal<string | null>(null);
  protected readonly cashError = signal<string | null>(null);
  protected readonly busy = signal(false);

  private readonly newNameInput = viewChild<ElementRef<HTMLInputElement>>('newNameInput');

  protected readonly statusMoves = (p: PortfolioRef): BookStatus[] => STATUS_MOVES[p.status];
  protected readonly statusAction = (to: BookStatus) => STATUS_ACTIONS[to];
  protected readonly statusChange = signal<{ p: PortfolioRef; to: BookStatus } | null>(null);
  protected readonly statusReason = signal('');
  protected readonly canSetStatus = computed(
    () => !this.busy() && this.statusReason().trim().length > 0,
  );

  protected readonly renaming = signal<PortfolioRef | null>(null);
  protected readonly renameTo = signal('');
  protected readonly canRename = computed(() => {
    const name = this.renameTo().trim();
    return !this.busy() && name.length > 0 && name !== this.renaming()?.name;
  });

  protected async create(): Promise<void> {
    const name = this.newName().trim();
    const cashText = String(this.newCash()).trim();
    const cash = cashText ? Number(cashText) : null;
    this.nameError.set(name ? null : t('Enter a name.'));
    this.cashError.set(
      cash === null || (Number.isFinite(cash) && cash > 0) ? null : t('Enter an amount above 0.'),
    );
    if (this.nameError() || this.cashError()) return;
    this.busy.set(true);
    try {
      const made = await this.api.create({ name, initial_cash: cash });
      this.newName.set('');
      this.newCash.set('');
      await this.refresh();
      this.toasts.success(
        made.initial_cash != null
          ? t('Opened {name} with {cash}. Follow a strategy on it to trade it.', {
              name: made.name,
              cash: formatMoney(made.initial_cash, { currency: made.base_currency }),
            })
          : t('Opened {name}. Follow a strategy on it to trade it.', { name: made.name }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  /** The empty state's action: straight to the new portfolio's name. */
  protected startNew(): void {
    const input = this.newNameInput()?.nativeElement;
    input?.scrollIntoView?.({ block: 'center' });
    input?.focus();
  }

  protected openStatus(p: PortfolioRef, to: BookStatus): void {
    this.statusReason.set('');
    this.statusChange.set({ p, to });
  }

  protected closeStatus(): void {
    this.statusChange.set(null);
  }

  protected async setStatus(): Promise<void> {
    const change = this.statusChange();
    if (!change || !this.canSetStatus()) return;
    this.busy.set(true);
    try {
      const done = await this.api.setStatus(change.p.id, change.to, this.statusReason().trim());
      this.closeStatus();
      await this.refresh();
      this.toasts.success(t(STATUS_ACTIONS[change.to].done, { name: done.name }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  protected openRename(p: PortfolioRef): void {
    this.renameTo.set(p.name);
    this.renaming.set(p);
  }

  protected closeRename(): void {
    this.renaming.set(null);
  }

  protected async rename(): Promise<void> {
    const p = this.renaming();
    if (!p || !this.canRename()) return;
    this.busy.set(true);
    try {
      const done = await this.api.rename(p.id, this.renameTo().trim());
      this.closeRename();
      await this.refresh();
      this.toasts.success(t('Renamed {from} to {to}.', { from: p.name, to: done.name }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  constructor() {
    void this.ctx.load();
  }

  protected reload(): void {
    void this.ctx.load(true);
  }

  private async refresh(): Promise<void> {
    await this.ctx.load(true);
  }
}
