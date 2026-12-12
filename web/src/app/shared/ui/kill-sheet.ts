import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  model,
  resource,
  signal,
} from '@angular/core';

import { HaltsService } from '../../api/halts.service';
import type { KillSwitchRequest } from '../../api/models';
import { OrderDraftsService } from '../../api/order-drafts.service';
import { SessionService } from '../../core/auth/session.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { toApiError } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { ModeStamp } from './mode-stamp';
import { Sheet } from './sheet';

type KillScope = KillSwitchRequest['scope'];

/**
 * How to stop at the broker when Stonks cannot be reached (REQ-PORT-UX-13).
 * On GitHub, so it opens even when Stonks itself is down.
 */
export const BROKER_RUNBOOK_URL =
  'https://github.com/sleousis/Stonks/blob/main/docs/runbooks/broker-outage.md#when-stonks-itself-is-down';

/** Filled in so a trader in a hurry can stop with one more tap. The audit log records who. */
export const DEFAULT_KILL_REASON = msg('Stopped by me.');

/**
 * The Stop trading sheet (UX-01): the kill switch in two taps from any
 * page. Scope starts on the portfolio the trader is looking at, the reason
 * is filled in, and the PAPER or LIVE stamp sits next to the one red
 * button. A trader with one portfolio sees no scope choice: theirs and all
 * of theirs are the same (PO-13). Resuming is the red bar's Resume.
 */
@Component({
  selector: 'app-kill-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Sheet, ModeStamp, TranslatePipe],
  template: `
    <app-sheet
      [open]="open()"
      [wide]="true"
      labelledBy="kill-sheet-title"
      describedBy="kill-sheet-message"
      (dismiss)="close()"
    >
      @if (open()) {
        <form class="sheet-form kill-form" novalidate (submit)="$event.preventDefault(); submit()">
          <div class="kill-head">
            <h2 id="kill-sheet-title">{{ 'Stop trading' | t }}</h2>
            <app-mode-stamp [live]="live()" />
          </div>
          <p id="kill-sheet-message" class="sheet-message">
            {{
              'New orders stop at once. No position is closed. Approved orders not yet sent are held, and orders still working at your broker are cancelled. Resume from the red bar or from Stop and resume.'
                | t
            }}
          </p>
          @if (waitingLine(); as w) {
            <!-- The cost of stopping, stated before the person confirms (ux-ease, flow 3). -->
            <p class="waiting-line">{{ w }}</p>
          }

          @if (showScope()) {
            <fieldset class="choices">
              <legend>{{ 'Stop for' | t }}</legend>
              @if (picked(); as p) {
                <label class="check">
                  <input
                    type="radio"
                    name="kill-sheet-scope"
                    value="portfolio"
                    [checked]="scope() === 'portfolio'"
                    (change)="scope.set('portfolio')"
                  />
                  <span>{{ p.name }}</span>
                </label>
              }
              <label class="check">
                <input
                  type="radio"
                  name="kill-sheet-scope"
                  value="user"
                  [checked]="scope() === 'user'"
                  (change)="scope.set('user')"
                />
                <span>{{ 'All your portfolios' | t }}</span>
              </label>
              @if (canGlobal()) {
                <label class="check">
                  <input
                    type="radio"
                    name="kill-sheet-scope"
                    value="global"
                    [checked]="scope() === 'global'"
                    (change)="scope.set('global')"
                  />
                  <span>{{ 'Every portfolio, for every trader' | t }}</span>
                </label>
              }
            </fieldset>
          }

          <fieldset class="choices">
            <legend>{{ 'What stops' | t }}</legend>
            <label class="check">
              <input
                type="radio"
                name="kill-sheet-stops"
                value="all"
                [checked]="!buysOnly()"
                (change)="buysOnly.set(false)"
              />
              <span>{{ 'All new orders' | t }}</span>
            </label>
            <label class="check">
              <input
                type="radio"
                name="kill-sheet-stops"
                value="buys"
                [checked]="buysOnly()"
                (change)="buysOnly.set(true)"
              />
              <span
                >{{ 'Stop new buys only' | t }}
                <span class="muted">{{ '(sells and exits still go out)' | t }}</span></span
              >
            </label>
          </fieldset>

          <div class="field">
            <label for="kill-sheet-reason">{{ 'Reason' | t }}</label>
            <input
              id="kill-sheet-reason"
              class="input"
              maxlength="500"
              aria-describedby="kill-sheet-reason-hint"
              [attr.aria-invalid]="!!reasonError()"
              [value]="reason()"
              (input)="reason.set($any($event.target).value)"
            />
            @if (reasonError(); as e) {
              <p id="kill-sheet-reason-hint" class="error" role="alert">{{ e }}</p>
            } @else {
              <p id="kill-sheet-reason-hint" class="hint">
                {{ 'Kept in the audit log. Edit it if you like.' | t }}
              </p>
            }
          </div>

          @if (unreachable(); as u) {
            <!-- The press did not reach Stonks: say so, and where to stop instead (REQ-PORT-UX-13). -->
            <div class="callout unreachable" data-tone="error" role="alert">
              <p>{{ u }}</p>
              <p>
                {{
                  'Trading may not have stopped. If it must stop now, stop it at your broker.' | t
                }}
                <a [href]="runbookUrl" target="_blank" rel="noopener">{{
                  'How to stop at your broker' | t
                }}</a>
              </p>
            </div>
          }

          <div class="sheet-actions">
            <button type="button" class="btn" (click)="close()">{{ 'Cancel' | t }}</button>
            <button
              type="submit"
              class="btn btn-danger"
              [disabled]="busy()"
              [attr.aria-busy]="busy()"
            >
              {{ busy() ? ('Stopping…' | t) : ('Stop trading' | t) }}
            </button>
          </div>
        </form>
      }
    </app-sheet>
  `,
  styles: `
    .choices {
      display: grid;
      gap: var(--space-1);
      min-width: 0;
      margin: 0;
      padding: 0;
      border: 0;
    }
    legend {
      padding: 0;
      margin-bottom: var(--space-1);
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
    }
    .check {
      align-items: flex-start;
      padding-block: var(--space-1);
    }
    .check input {
      flex: none;
      margin-top: 3px;
    }
    .check span {
      overflow-wrap: anywhere;
    }
    /* The money mode sits beside the title, before any choice, at every width. */
    .kill-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2) var(--space-3);
    }
    .kill-head h2 {
      margin: 0;
    }
    .kill-head app-mode-stamp {
      flex: none;
    }
    .unreachable {
      display: grid;
      gap: var(--space-1);
    }
    .unreachable p {
      margin: 0;
    }
    .waiting-line {
      margin: 0;
      color: var(--ink);
      font-weight: var(--weight-semibold);
    }
  `,
})
export class KillSheet {
  /** Two-way: the strip opens it, the sheet closes itself. */
  readonly open = model(false);

  private readonly api = inject(HaltsService);
  private readonly state = inject(HaltStateService);
  private readonly portfolios = inject(PortfolioContextService);
  private readonly session = inject(SessionService);
  private readonly drafts = inject(OrderDraftsService);

  protected readonly canGlobal = computed(() => this.session.can('killswitch.global'));
  /**
   * The scope choice, only when it changes something: an admin, or a trader
   * with more than one portfolio.
   */
  protected readonly showScope = computed(
    () => this.canGlobal() || this.portfolios.options().length > 1,
  );
  /** The portfolio the trader is looking at (the picker's choice or their default). */
  protected readonly picked = this.portfolios.current;

  /** Starts on the picked portfolio each time the sheet opens. */
  /**
   * What resets the scope: opening the sheet, or another portfolio picked.
   * A string, so a re-read of the same portfolio (a new object) never
   * throws away the trader's choice.
   */
  private readonly scopeKey = computed(
    () => ({
      open: this.open(),
      id: this.picked()?.id ?? null,
    }),
    { equal: (a, b) => a.open === b.open && a.id === b.id },
  );
  protected readonly scope = linkedSignal<{ open: boolean; id: string | null }, KillScope>({
    source: this.scopeKey,
    computation: ({ id }) => (id ? 'portfolio' : 'user'),
  });
  protected readonly buysOnly = linkedSignal({ source: this.open, computation: () => false });
  protected readonly reason = linkedSignal({
    source: this.open,
    computation: () => t(DEFAULT_KILL_REASON),
  });
  protected readonly busy = signal(false);
  /** The last press never reached Stonks: what happened, in its words. Cleared on open. */
  protected readonly unreachable = linkedSignal<boolean, string | null>({
    source: this.open,
    computation: () => null,
  });
  protected readonly runbookUrl = BROKER_RUNBOOK_URL;

  /**
   * The person's suggested orders that wait for approval, read each time the
   * sheet opens: Stop trading holds the ones it covers and resume brings them
   * back with the time they had left (REQ-UX-SAFE-4). Strategy tickets stay
   * as they are and are never sent while trading is stopped.
   */
  private readonly waiting = resource({
    params: () => (this.open() ? {} : undefined),
    loader: () => this.drafts.list('pending'),
  });

  /** "2 orders waiting for your approval are held ...", or null when the scope holds none. */
  protected readonly waitingLine = computed(() => {
    const scope = this.scope();
    // Other people's orders cannot be counted from here: state the cost without a number.
    if (scope === 'global') {
      return t(
        'Orders waiting for approval on every portfolio are held and come back when you resume.',
      );
    }
    const list = this.waiting.hasValue() ? this.waiting.value() : [];
    const id = this.picked()?.id ?? null;
    const n = list.filter(
      (d) => d.status === 'pending' && (scope === 'user' || d.portfolio_id === id),
    ).length;
    if (!n) return null;
    return n === 1
      ? t('1 order waiting for your approval is held and comes back when you resume.')
      : t('{n} orders waiting for your approval are held and come back when you resume.', {
          n,
        });
  });

  protected readonly reasonError = computed(() =>
    this.reason().trim() ? null : t('Say why in a few words. Others read it before they resume.'),
  );

  /** Real money when the covered portfolio (or any of the trader's) trades live. */
  protected readonly live = computed(() =>
    this.scope() === 'portfolio'
      ? this.picked()?.trading === 'live'
      : this.portfolios.options().some((p) => p.trading === 'live'),
  );

  protected close(): void {
    if (!this.busy()) this.open.set(false);
  }

  protected async submit(): Promise<void> {
    if (this.busy() || this.reasonError()) return;
    const scope = this.scope();
    const body: KillSwitchRequest = {
      scope,
      reason: this.reason().trim(),
      buys_only: this.buysOnly(),
      portfolio_id: scope === 'portfolio' ? (this.picked()?.id ?? null) : null,
    };
    this.busy.set(true);
    this.unreachable.set(null);
    try {
      const halt = await this.api.kill(body);
      // The rail turns red at once; no toast competes with it (ux-ease, flow 1).
      this.state.add(halt);
      this.busy.set(false);
      this.open.set(false);
      void this.state.refresh();
    } catch (err) {
      // The error interceptor already showed the API's message. A press that
      // never reached Stonks also says so here, with the way to stop at the
      // broker, because the person may need trading stopped now.
      const apiError = toApiError(err);
      if (apiError.isNetwork) this.unreachable.set(apiError.message);
      this.busy.set(false);
    }
  }
}
