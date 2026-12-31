import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  resource,
  signal,
} from '@angular/core';

import { LiveService } from '../../api/live.service';
import type { StopChoiceBody } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDateTime } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';

/**
 * Protective stops before real money (REQ-EXEC-DOWN-2, owner decision
 * EXEC12): turn them on for this portfolio, or accept in writing that its
 * positions have none while Stonks is off. They are never on by
 * themselves. Either choice needs a fresh code. At a broker that cannot hold
 * a stop (eToro, REQ-EXEC-DOWN-10) the card says so and offers only the
 * second.
 */
@Component({
  selector: 'app-live-stops-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, PermissionNote, StatusPill, ErrorState, LoadingState, TranslatePipe],
  template: `
    <section class="panel" aria-labelledby="stops-title">
      <div class="panel-head">
        <h2 id="stops-title">{{ 'Protective stops' | t }}</h2>
        @if (view.hasValue()) {
          <app-status-pill
            [status]="state()"
            [label]="stateLabel()"
            [tone]="state() === 'on' ? 'positive' : 'warn'"
            form="lamp"
          />
        }
      </div>
      <div class="panel-body stack">
        @if (view.error(); as err) {
          <app-error-state
            [title]="'Could not load the stops' | t"
            [error]="err"
            (retry)="view.reload()"
          />
        } @else if (!view.hasValue()) {
          <app-loading-state [label]="'Loading the stops' | t" [rows]="2" />
        } @else {
          @let v = view.value();
          @if (v.stop_note; as why) {
            <p>
              {{
                'A protective stop waits at your broker and sells when the price falls too far, even while Stonks is off.'
                  | t
              }}
            </p>
            <p class="callout" data-tone="warn" data-testid="stops-not-held">
              {{
                '{why}. Before real money, accept in writing that you have none.'
                  | t: { why: why | t }
              }}
            </p>
          } @else {
            <p>
              {{
                'A protective stop waits at your broker and sells when the price falls too far, even while Stonks is off. Before real money you turn them on, or accept in writing that you have none.'
                  | t
              }}
            </p>
          }
          @if (v.stops_required && !v.stop_note) {
            <p class="muted" data-testid="stops-required">
              {{ 'Your limits turn stops on for every portfolio.' | t }}
            </p>
          } @else if (v.accepted_at) {
            <p [class.callout]="!v.stop_note" data-tone="warn" data-testid="stops-accepted">
              {{ 'You accepted the risk on {time}.' | t: { time: time(v.accepted_at) } }}
            </p>
          }
          @if (canTurnOn() || canAccept()) {
            <div class="actions">
              @if (canTurnOn()) {
                <button
                  type="button"
                  class="btn btn-primary"
                  [disabled]="!canManage()"
                  [appBusy]="busy()"
                  (click)="turnOn()"
                >
                  {{ 'Turn stops on' | t }}
                </button>
              }
              @if (canAccept()) {
                <button
                  type="button"
                  class="btn"
                  [disabled]="!canManage()"
                  [appBusy]="busy()"
                  (click)="accept()"
                >
                  {{ 'Trade without stops' | t }}
                </button>
              }
              <app-permission-note permission="live.manage" />
            </div>
          }
        }
      </div>
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .stack {
      display: grid;
      gap: var(--space-3);
      min-width: 0;
    }
    p {
      margin: 0;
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
export class LiveStopsCard {
  private readonly live = inject(LiveService);
  private readonly confirm = inject(ConfirmService);
  private readonly stepUp = inject(StepUpService);
  private readonly toasts = inject(ToastService);
  private readonly session = inject(SessionService);

  readonly portfolioId = input.required<string>();
  /** The choice changed, so the gate report needs a fresh read. */
  readonly changed = output<void>();

  protected readonly canManage = computed(() => this.session.can('live.manage'));
  protected readonly busy = signal(false);
  protected readonly time = (v: string) => formatDateTime(v);

  protected readonly view = resource({
    params: () => ({ id: this.portfolioId() }),
    loader: ({ params }) => this.live.stops(params.id),
  });

  /** Stops count as on only where the broker can hold one. */
  protected readonly state = computed<'on' | 'accepted' | 'off'>(() => {
    if (!this.view.hasValue()) return 'off';
    const v = this.view.value();
    if (v.stops_on && !v.stop_note) return 'on';
    return v.accepted_at ? 'accepted' : 'off';
  });
  protected readonly canTurnOn = computed(() => {
    if (!this.view.hasValue()) return false;
    const v = this.view.value();
    return !v.stops_on && !v.stops_required && !v.stop_note;
  });
  /** Limits that ask for stops everywhere leave no choice, unless the broker holds none. */
  protected readonly canAccept = computed(() => {
    if (!this.view.hasValue()) return false;
    const v = this.view.value();
    return !v.accepted_at && (!v.stops_required || !!v.stop_note);
  });
  protected readonly stateLabel = computed(() => {
    const s = this.state();
    if (s === 'on') return t('On');
    return s === 'accepted' ? t('Off, risk accepted') : t('Off, not decided');
  });

  protected async turnOn(): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Turn protective stops on?'),
      message: t('Each position this portfolio buys gets a stop at your broker after it fills.'),
      confirmLabel: t('Turn stops on'),
    });
    if (ok) await this.choose({ choice: 'stops_on' }, t('Protective stops are on.'));
  }

  protected async accept(): Promise<void> {
    if (!this.view.hasValue()) return;
    const v = this.view.value();
    const ok = await this.confirm.confirm({
      title: t('Trade without stops?'),
      message: t(v.accept_statement ?? ''),
      confirmLabel: t('Accept the risk'),
      tone: 'danger',
      typedConfirmation: v.accept_phrase,
    });
    if (!ok) return;
    await this.choose(
      { choice: 'accept_risk', confirm: v.accept_phrase ?? '' },
      t('Saved. This portfolio trades without stops.'),
    );
  }

  private async choose(body: StopChoiceBody, done: string): Promise<void> {
    if (!(await this.stepUp.ensure(t('Protective stops')))) return;
    this.busy.set(true);
    try {
      this.view.set(await this.live.chooseStops(this.portfolioId(), body));
      this.toasts.success(done);
      this.changed.emit();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
