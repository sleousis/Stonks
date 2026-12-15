import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  InjectionToken,
  computed,
  effect,
  inject,
  linkedSignal,
  model,
  resource,
  signal,
  untracked,
} from '@angular/core';

import { HaltsService } from '../../api/halts.service';
import type { HaltView, KillSwitchRequest } from '../../api/models';
import { OrderDraftsService } from '../../api/order-drafts.service';
import { SessionService } from '../../core/auth/session.service';
import { BROKER_RUNBOOK_URL } from '../../core/halts/broker-runbook';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { toApiError } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { ModeStamp } from './mode-stamp';
import { Sheet } from './sheet';
import { PermissionNote } from './permission-note';

type KillScope = KillSwitchRequest['scope'];

/**
 * How long Stop trading waits for Stonks to answer before it says trading
 * was NOT stopped and offers Try again (REQ-UX-SAFE-10, never stall).
 */
export const KILL_ANSWER_MS = new InjectionToken<number>('KILL_ANSWER_MS', {
  providedIn: 'root',
  factory: () => 15_000,
});

/** No answer within {@link KILL_ANSWER_MS}. */
class NoAnswer extends Error {}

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
  imports: [PermissionNote, Sheet, ModeStamp, TranslatePipe],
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
          @if (offline()) {
            <!-- Offline: say so before the press, and name the other ways to stop (REQ-UX-RESIL-2). -->
            <div class="callout offline" data-tone="warn" role="alert">
              <p>{{ 'You are offline. Stop trading needs a connection.' | t }}</p>
              <p>
                {{
                  'To stop now, send /kill to the Stonks bot in Telegram, or stop at your broker.'
                    | t
                }}
                <a [href]="runbookUrl" target="_blank" rel="noopener">{{
                  'How to stop at your broker' | t
                }}</a>
              </p>
            </div>
          }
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
              } @else {
                <app-permission-note permission="killswitch.global" [action]="everyone" />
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

          @if (failure(); as f) {
            <!-- The stop failed: one line says trading was NOT stopped, never a success
                 the server did not give (REQ-UX-SAFE-10). A press that never reached
                 Stonks also says where to stop instead (REQ-PORT-UX-13). -->
            <div
              class="callout not-stopped"
              [class.unreachable]="f.network"
              data-tone="error"
              role="alert"
            >
              <p>
                <strong>{{ f.headline }}</strong> {{ f.why }}
              </p>
              @if (f.network) {
                <p>
                  {{
                    'Trading may not have stopped. If it must stop now, stop it at your broker.' | t
                  }}
                  <a [href]="runbookUrl" target="_blank" rel="noopener">{{
                    'How to stop at your broker' | t
                  }}</a>
                </p>
              }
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
              {{
                busy() ? ('Stopping…' | t) : failure() ? ('Try again' | t) : ('Stop trading' | t)
              }}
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
    .not-stopped,
    .offline {
      display: grid;
      gap: var(--space-1);
    }
    .not-stopped p,
    .offline p {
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
  private readonly answerMs = inject(KILL_ANSWER_MS);

  protected readonly everyone = msg('Every portfolio, for every trader');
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
  /**
   * The last press failed: the line that says trading was NOT stopped, why,
   * and whether it never reached Stonks. Cleared on open.
   */
  protected readonly failure = linkedSignal<
    boolean,
    { headline: string; why: string; network: boolean } | null
  >({
    source: this.open,
    computation: () => null,
  });
  /** The browser says it has no connection (REQ-UX-RESIL-2). */
  protected readonly offline = signal(globalThis.navigator?.onLine === false);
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
    const n = this.heldCount(scope);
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

  /**
   * The last press that may still land. The halt is recorded before the
   * cancels go to the broker, so the live halt state can show it while the
   * call still waits for a slow broker (REQ-PORT-HALT-9).
   */
  private readonly press = signal<{
    body: KillSwitchRequest;
    known: ReadonlySet<number>;
    receipt: string;
  } | null>(null);
  private readonly landed = computed(() => {
    const p = this.press();
    if (!p) return null;
    const meId = this.session.me()?.user_id ?? null;
    return (
      this.state
        .active()
        .find(
          (h) =>
            h.active &&
            h.kind === 'kill' &&
            h.scope === p.body.scope &&
            (h.scope !== 'portfolio' || h.portfolio_id === p.body.portfolio_id) &&
            (h.scope !== 'user' || h.user_id === meId) &&
            (h.halt === 'all' || !!p.body.buys_only) &&
            !p.known.has(h.id),
        ) ?? null
    );
  });

  constructor() {
    effect(() => {
      const halt = this.landed();
      if (halt) untracked(() => this.stopped(halt));
    });
    const update = () => this.offline.set(globalThis.navigator?.onLine === false);
    globalThis.addEventListener?.('online', update);
    globalThis.addEventListener?.('offline', update);
    inject(DestroyRef).onDestroy(() => {
      globalThis.removeEventListener?.('online', update);
      globalThis.removeEventListener?.('offline', update);
    });
  }

  /** How many of the person's waiting orders the scope holds (null for every portfolio). */
  private heldCount(scope: KillScope): number | null {
    if (scope === 'global') return null;
    const list = this.waiting.hasValue() ? this.waiting.value() : [];
    const id = this.picked()?.id ?? null;
    return list.filter((d) => d.status === 'pending' && (scope === 'user' || d.portfolio_id === id))
      .length;
  }

  /**
   * What the stop did, in plain words, for the rail (REQ-UX-SAFE-11):
   * "Trading stopped for Main. 2 orders waiting for approval are held." The
   * rail adds what came of the cancels at the broker, as each result comes.
   */
  private receipt(scope: KillScope, buysOnly: boolean): string {
    const who =
      scope === 'portfolio'
        ? (this.picked()?.name ?? t('this portfolio'))
        : scope === 'user'
          ? t('all your portfolios')
          : t('every portfolio');
    const parts = [
      buysOnly
        ? t('New buys stopped for {who}.', { who })
        : t('Trading stopped for {who}.', { who }),
    ];
    const held = this.heldCount(scope);
    if (held === 1) parts.push(t('1 order waiting for approval is held.'));
    else if (held) parts.push(t('{n} orders waiting for approval are held.', { n: held }));
    return parts.join(' ');
  }

  /** The halt is on: the rail turns red at once and names what stopped. */
  private stopped(halt: HaltView): void {
    const press = this.press();
    if (!press) return;
    this.press.set(null);
    // No toast competes with the rail (ux-ease, flow 1; REQ-UX-SAFE-11).
    this.state.add(halt, press.receipt);
    this.busy.set(false);
    this.open.set(false);
    void this.state.refresh();
  }

  /** The kill call, or {@link NoAnswer} once the wait runs out. A late answer still lands. */
  private killWithin(body: KillSwitchRequest, receipt: string): Promise<HaltView> {
    const call = this.api.kill(body);
    let timer: ReturnType<typeof setTimeout> | undefined;
    const wait = new Promise<never>((_, reject) => {
      timer = setTimeout(() => reject(new NoAnswer()), this.answerMs);
    });
    return Promise.race([call, wait]).finally(() => {
      clearTimeout(timer);
      // An answer after the wait ran out: the rail shows it at once.
      void call.then(
        (halt) => {
          if (!this.open() || this.failure()) this.state.add(halt, receipt);
        },
        () => undefined,
      );
    });
  }

  protected close(): void {
    if (this.busy()) return;
    this.press.set(null);
    this.open.set(false);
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
    this.failure.set(null);
    const receipt = this.receipt(scope, body.buys_only ?? false);
    const press = { body, receipt, known: new Set(this.state.active().map((h) => h.id)) };
    this.press.set(press);
    try {
      const halt = await this.killWithin(body, receipt);
      if (this.press() === press) this.stopped(halt);
    } catch (err) {
      // The live halt state showed the stop before the call ended.
      if (this.press() !== press) return;
      // The error interceptor already toasted the API's message. The sheet
      // stays open and says in one line that trading was NOT stopped. A press
      // that never reached Stonks also points to the broker, because the
      // person may need trading stopped now.
      if (err instanceof NoAnswer) {
        this.failure.set({
          headline: t('Trading was NOT stopped.'),
          why: t('Stonks did not answer in time. Try again, or stop at your broker.'),
          network: true,
        });
        // If the stop did land, this read shows it and the sheet closes.
        void this.state.refresh();
      } else {
        this.press.set(null);
        const apiError = toApiError(err);
        this.failure.set({
          headline: apiError.isNetwork
            ? t('Trading was NOT confirmed stopped.')
            : t('Trading was NOT stopped.'),
          why: apiError.message,
          network: apiError.isNetwork,
        });
      }
      this.busy.set(false);
    }
  }
}
