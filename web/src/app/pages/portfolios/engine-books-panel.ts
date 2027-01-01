import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { EngineBookView } from '../../api/models';
import { StreamService } from '../../api/stream.service';
import { SessionService } from '../../core/auth/session.service';
import { formatMoney, formatPercent, formatTime } from '../../core/format/format';
import { QtyPipe } from '../../shared/format.pipes';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { PermissionNote } from '../../shared/ui/permission-note';
import { Sheet } from '../../shared/ui/sheet';
import { ErrorState } from '../../shared/ui/states';
import { TickerName } from '../../shared/ticker/ticker-name';

const REASON_MIN = 3;
const REASON_MAX = 500;

type LoadState = 'loading' | 'ready' | 'failed';

/**
 * Portfolio > Portfolios: the intraday engine books on your portfolios
 * (owner decision ADV4, REQ-ADV-IMON-8). Each book shows whether the
 * engine runs, today's intraday P&L, its open orders and the halts in
 * force, and Stop this engine book stops trading on its portfolio. A trader
 * sees and stops only their own books, an admin every book (the API
 * decides). Nothing shows when no portfolio has an engine book.
 */
@Component({
  selector: 'app-engine-books-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TickerName,
    QtyPipe,
    TranslatePipe,
    RouterLink,
    ModeStamp,
    PermissionNote,
    Sheet,
    ErrorState,
  ],
  template: `
    @if (state() === 'failed') {
      <section class="page-section" aria-labelledby="engine-books-title">
        <h2 id="engine-books-title">{{ 'Intraday engine books' | t }}</h2>
        <app-error-state
          [title]="'Could not load your engine books' | t"
          [error]="loadError"
          (retry)="load()"
        />
      </section>
    } @else if (state() === 'loading') {
      <!-- Takes no room: most people have no engine book, so a block here
           would come and go and move the page (REQ-UX-PAGE-8). -->
      <p class="visually-hidden" role="status">{{ 'Loading your engine books' | t }}</p>
    } @else if (books().length > 0) {
      <section class="page-section" aria-labelledby="engine-books-title">
        <div class="section-head">
          <h2 id="engine-books-title">
            {{ 'Intraday engine books' | t }} <span class="count num">{{ books().length }}</span>
          </h2>
        </div>
        @if (!engineEnabled()) {
          <p class="muted note">
            {{
              'Intraday trading is turned off, so these books trade nothing today. An admin turns it on in System settings.'
                | t
            }}
          </p>
        }
        <ul class="list">
          @for (b of books(); track b.id) {
            <!-- The server's own stamp: an admin sees books their portfolio list never holds. -->
            <li class="engine-book" [class.live-frame]="b.live">
              <div class="head">
                <app-mode-stamp [live]="b.live" size="sm" />
                <span class="name">{{ b.id }}</span>
                <span class="muted">{{
                  b.portfolio_name ?? ('A portfolio of someone else' | t)
                }}</span>
                <span class="state" [class.stopped]="b.stopped">{{ stateText(b) }}</span>
              </div>
              @if (b.delayed_data) {
                <p class="tag">{{ 'Delayed data: practice only, quotes arrive late.' | t }}</p>
              }
              <dl class="figures">
                <div>
                  <dt>{{ 'Intraday P&L' | t }}</dt>
                  <dd class="num">{{ money(b.pnl, b) }}</dd>
                </div>
                <div>
                  <dt>{{ 'Day return' | t }}</dt>
                  <dd class="num">{{ percent(b.day_return) }}</dd>
                </div>
                <div>
                  <dt>{{ 'As of' | t }}</dt>
                  <dd class="num">{{ time(b.pnl_at) }}</dd>
                </div>
              </dl>
              <h3 class="sub">{{ 'Open orders' | t }}</h3>
              @if ((b.open_orders ?? []).length === 0) {
                <p class="muted">{{ noOrdersText(b) }}</p>
              } @else {
                <ul class="rows">
                  @for (o of b.open_orders; track o.client_id) {
                    <li>
                      <span class="side">{{ o.side }}</span>
                      <span class="num">{{ o.quantity | qty }}</span>
                      <span>{{ o.ticker }}</span> <app-ticker-name inline [ticker]="o.ticker" />
                      <span class="muted">{{ o.status }}</span>
                    </li>
                  }
                </ul>
              }
              @if ((b.halts ?? []).length > 0) {
                <h3 class="sub">{{ 'Halts in force' | t }}</h3>
                <ul class="rows">
                  @for (h of b.halts; track h.id) {
                    <li>
                      <span>{{
                        h.halt === 'buys' ? ('No new buys' | t) : ('No new orders' | t)
                      }}</span>
                      <span class="muted">{{ h.reason }}</span>
                    </li>
                  }
                </ul>
              }
              <div class="actions">
                @if (b.stopped) {
                  <a class="btn btn-compact" routerLink="/ops/halts">{{ 'Resume trading' | t }}</a>
                } @else if (canStop()) {
                  <button type="button" class="btn btn-danger btn-compact" (click)="openStop(b)">
                    {{ 'Stop this engine book' | t }}
                  </button>
                } @else {
                  <app-permission-note permission="killswitch.user" [action]="stopAction" />
                }
              </div>
            </li>
          }
        </ul>
      </section>
    }

    <app-sheet
      [open]="!!stopping()"
      labelledBy="stop-engine-book-title"
      describedBy="stop-engine-book-message"
      (dismiss)="closeStop()"
    >
      @if (stopping(); as b) {
        <form
          id="stop-engine-book-form"
          class="sheet-form"
          (submit)="$event.preventDefault(); stop()"
          novalidate
        >
          <h2 id="stop-engine-book-title">{{ 'Stop {id}?' | t: { id: b.id } }}</h2>
          <p id="stop-engine-book-message" class="sheet-message">
            {{
              'Trading stops on {portfolio}: the engine cancels its working orders and sends nothing new, and the daily run on this portfolio stops too. Resume it from Stop and resume.'
                | t: { portfolio: b.portfolio_name ?? ('a portfolio of someone else' | t) }
            }}
          </p>
          <div class="field">
            <label for="stop-engine-book-reason">{{ 'Reason' | t }}</label>
            <textarea
              id="stop-engine-book-reason"
              class="input"
              rows="2"
              [attr.maxlength]="reasonMax"
              [value]="reason()"
              (input)="reason.set($any($event.target).value)"
            ></textarea>
          </div>
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="closeStop()">{{ 'Cancel' | t }}</button>
            <button
              type="submit"
              class="btn btn-danger"
              [disabled]="!canSubmit()"
              [attr.aria-busy]="busy()"
            >
              {{ 'Stop book' | t }}
            </button>
          </div>
        </form>
      }
    </app-sheet>
  `,
  styles: `
    :host {
      display: block;
    }
    .note {
      margin-bottom: var(--space-3);
      font-size: var(--text-sm);
    }
    .list,
    .rows {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .engine-book {
      display: grid;
      gap: var(--space-2);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    /* Real money sits inside its brass frame, never under it. */
    .engine-book.live-frame {
      padding: var(--space-3);
    }
    .head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .name {
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    .state {
      margin-left: auto;
      font-size: var(--text-sm);
    }
    .state.stopped {
      color: var(--down);
    }
    .tag {
      font-size: var(--text-sm);
    }
    .figures {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(7rem, 1fr));
      gap: var(--space-2);
      margin: 0;
    }
    .figures dt {
      font-size: var(--text-xs);
    }
    .figures dd {
      margin: 0;
    }
    .sub {
      font-size: var(--text-sm);
      font-weight: var(--weight-semibold);
    }
    .rows li {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      padding: var(--space-1) 0;
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .side {
      text-transform: uppercase;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .actions .btn {
      min-height: 44px;
    }
  `,
})
export class EngineBooksPanel {
  private readonly api = inject(StreamService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  protected readonly reasonMax = REASON_MAX;
  protected readonly loadError = new Error(t('Check your connection and try again.'));
  protected readonly state = signal<LoadState>('loading');
  protected readonly books = signal<EngineBookView[]>([]);
  protected readonly engineEnabled = signal(true);
  protected readonly stopAction = msg('Stop this engine book');
  protected readonly canStop = computed(() => this.session.can('killswitch.user'));

  protected readonly stopping = signal<EngineBookView | null>(null);
  protected readonly reason = signal('');
  protected readonly busy = signal(false);
  protected readonly canSubmit = computed(
    () => !this.busy() && this.reason().trim().length >= REASON_MIN,
  );

  constructor() {
    void this.load();
  }

  async load(): Promise<void> {
    // A reload after Stop keeps the list on screen instead of a skeleton.
    if (this.state() !== 'ready') this.state.set('loading');
    try {
      const view = await this.api.engineBooks();
      this.books.set(view.items);
      this.engineEnabled.set(view.engine_enabled);
      this.state.set('ready');
    } catch {
      this.state.set('failed');
    }
  }

  /** No order is listed: there is none, or they belong to someone else and only the count shows. */
  protected noOrdersText(b: EngineBookView): string {
    const n = b.open_orders_count ?? 0;
    if (!n) return t('No open orders.');
    return n === 1
      ? t('1 open order. Only the owner sees it.')
      : t('{n} open orders. Only the owner sees them.', { n });
  }

  protected stateText(b: EngineBookView): string {
    if (b.stopped) return t('Stopped');
    return b.running ? t('Running') : t('Not running');
  }

  protected money(v: number | null | undefined, b: EngineBookView): string {
    return formatMoney(v, { currency: b.currency, signed: true });
  }

  protected percent(v: number | null | undefined): string {
    return formatPercent(v, { signed: true });
  }

  protected time(v: string | null | undefined): string {
    return formatTime(v);
  }

  protected openStop(b: EngineBookView): void {
    this.reason.set('');
    this.stopping.set(b);
  }

  protected closeStop(): void {
    this.stopping.set(null);
  }

  protected async stop(): Promise<void> {
    const b = this.stopping();
    if (!b || !this.canSubmit()) return;
    this.busy.set(true);
    try {
      await this.api.stopEngineBook(b.id, this.reason().trim());
      this.closeStop();
      this.toasts.success(t('Stopped {id}. Resume it from Stop and resume.', { id: b.id }));
      await this.load();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
