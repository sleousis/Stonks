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

import { NotificationsService } from '../../api/notifications.service';
import { SubscriptionsService } from '../../api/subscriptions.service';
import { SessionService } from '../../core/auth/session.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from './busy-button';

/** One mute switch: the state, the busy flag and the call that flips it. */
function useMutes() {
  const api = inject(NotificationsService);
  const toasts = inject(ToastService);
  const session = inject(SessionService);
  const prefs = resource({ loader: () => api.preferences(true) });
  const muted = linkedSignal<ReadonlySet<string>>(
    () =>
      new Set(
        prefs.hasValue() ? (prefs.value().muted_strategies ?? []).map((m) => m.strategy_id) : [],
      ),
  );
  const busy = signal<string | null>(null);
  const canSet = computed(() => session.can('notifications.self'));
  async function set(strategyId: string, name: string, on: boolean): Promise<void> {
    busy.set(strategyId);
    try {
      const view = await api.setStrategyMute(strategyId, on);
      muted.set(new Set((view.muted_strategies ?? []).map((m) => m.strategy_id)));
      toasts.success(
        on
          ? t('{name} is muted. Its alerts stay in the Inbox.', { name })
          : t('{name} alerts reach you again.', { name }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      busy.set(null);
    }
  }
  return { prefs, muted, busy, canSet, set };
}

/**
 * Mute one strategy's alerts on push, Telegram, email and the webhook
 * until unmuted (REQ-NOTIF-PREF-2). The Inbox still gets them and urgent
 * alerts still come. For the strategy page:
 *
 *   <app-strategy-mute [strategyId]="id" [strategyName]="name" />
 */
@Component({
  selector: 'app-strategy-mute',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe],
  template: `
    @if (m.prefs.hasValue()) {
      <label class="mute">
        <input
          type="checkbox"
          role="switch"
          data-testid="strategy-mute"
          [checked]="m.muted().has(strategyId())"
          [disabled]="!m.canSet()"
          [appBusy]="m.busy() !== null"
          (change)="m.set(strategyId(), strategyName(), $any($event.target).checked)"
        />
        <span>{{ 'Mute its alerts' | t }}</span>
      </label>
      <p class="hint">{{ 'They still show in your Inbox. Urgent alerts still come.' | t }}</p>
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-1);
    }
    .mute {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      cursor: pointer;
    }
    .mute input {
      width: 20px;
      height: 20px;
      accent-color: var(--accent);
    }
    .hint {
      color: var(--muted);
      font-size: var(--text-xs);
    }
  `,
})
export class StrategyMute {
  readonly strategyId = input.required<string>();
  readonly strategyName = input.required<string>();
  protected readonly m = useMutes();
}

/**
 * Alert settings: every strategy the person follows, each with a mute
 * switch (REQ-NOTIF-PREF-2).
 */
@Component({
  selector: 'app-strategy-mutes',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe],
  template: `
    @if (followed().length) {
      <section class="panel" aria-labelledby="mutes-title">
        <div class="panel-head">
          <h3 id="mutes-title">{{ 'Strategies you follow' | t }}</h3>
        </div>
        <div class="panel-body body">
          <p class="hint">
            {{
              'Mute a strategy to keep its alerts in the Inbox only. Urgent alerts about real money still come.'
                | t
            }}
          </p>
          <ul class="list">
            @for (s of followed(); track s.id) {
              <li>
                <label class="mute">
                  <input
                    type="checkbox"
                    role="switch"
                    [checked]="m.muted().has(s.id)"
                    [disabled]="!m.canSet()"
                    [appBusy]="m.busy() !== null"
                    (change)="m.set(s.id, s.name, $any($event.target).checked)"
                  />
                  <span>{{ 'Mute {name}' | t: { name: s.name } }}</span>
                </label>
              </li>
            }
          </ul>
        </div>
      </section>
    }
  `,
  styles: `
    .body {
      display: grid;
      gap: var(--space-2);
    }
    .hint {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .list {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .mute {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      cursor: pointer;
    }
    .mute input {
      width: 20px;
      height: 20px;
      accent-color: var(--accent);
    }
  `,
})
export class StrategyMutes {
  private readonly subs = inject(SubscriptionsService);
  protected readonly m = useMutes();
  private readonly list = resource({
    loader: async () => {
      try {
        return await this.subs.list();
      } catch {
        return [];
      }
    },
  });
  /** One row per strategy, whatever the number of portfolios it follows in. */
  protected readonly followed = computed(() => {
    const seen = new Map<string, string>();
    for (const s of this.list.hasValue() ? (this.list.value() ?? []) : []) {
      if (!seen.has(s.strategy_id)) seen.set(s.strategy_id, s.strategy_name || s.strategy_id);
    }
    return [...seen].map(([id, name]) => ({ id, name }));
  });
}
