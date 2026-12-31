import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { BusyButton } from '../../shared/ui/busy-button';
import type { OutsideChannelView } from '../../api/models';
import { NotificationsService } from '../../api/notifications.service';
import { SessionService } from '../../core/auth/session.service';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** Each step of the card: the channel, its words and where it is set up. */
const STEPS: readonly { channel: string; label: string; hint: string; fragment: string }[] = [
  {
    channel: 'webpush',
    label: msg('Turn on push on this device'),
    hint: msg('Alerts pop up on this phone or computer.'),
    fragment: 'notify-title',
  },
  {
    channel: 'telegram',
    label: msg('Link Telegram'),
    hint: msg('Signals reach your phone, even with no broker.'),
    fragment: 'telegram-title',
  },
  {
    channel: 'email',
    label: msg('Get alerts by email'),
    hint: msg('Choose which alerts come by email.'),
    fragment: 'webhook-title',
  },
];

/** The steps this server can offer: a channel it cannot send on is left out. */
export function setupSteps(outside: readonly OutsideChannelView[] | undefined) {
  const available = new Set((outside ?? []).filter((c) => c.available).map((c) => c.channel));
  return STEPS.filter((s) => available.has(s.channel));
}

/**
 * The one-time card on the Inbox (REQ-NOTIF-PREF-13): where alerts can reach
 * a person besides the Inbox, which always works. It shows until a channel
 * is set up or the person skips it, and then never again.
 */
@Component({
  selector: 'app-notification-setup-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, RouterLink, TranslatePipe],
  template: `
    @if (visible()) {
      <section class="panel setup" aria-labelledby="setup-title" data-testid="setup-card">
        <div class="panel-head">
          <h2 id="setup-title">{{ 'Where should alerts reach you?' | t }}</h2>
        </div>
        <div class="panel-body body">
          <p class="lead">
            {{
              'Everything always lands here in your Inbox. Pick one more place so you see alerts when Stonks is closed.'
                | t
            }}
          </p>
          <ul class="steps">
            @for (s of steps(); track s.channel) {
              <li>
                <a class="btn" routerLink="/notifications/settings" [fragment]="s.fragment">{{
                  s.label | t
                }}</a>
                <span class="hint">{{ s.hint | t }}</span>
              </li>
            }
          </ul>
          <button type="button" class="btn btn-ghost" [appBusy]="busy()" (click)="skip()">
            {{ 'Skip for now' | t }}
          </button>
        </div>
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    :host:has(.setup) {
      margin-bottom: var(--section-gap);
    }
    .body {
      display: grid;
      justify-items: start;
      gap: var(--space-3);
    }
    .lead {
      max-width: var(--measure);
      color: var(--ink-2);
    }
    .steps {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .steps li {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-3);
    }
    .steps .btn {
      min-height: var(--touch-min);
    }
    .hint {
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class NotificationSetupCard {
  private readonly api = inject(NotificationsService);
  private readonly session = inject(SessionService);

  private readonly hidden = signal(false);
  protected readonly busy = signal(false);
  private readonly prefs = resource({
    params: () => (this.session.can('notifications.self') ? true : undefined),
    loader: async () => {
      try {
        return await this.api.preferences(true);
      } catch {
        return null; // the card is a nicety: no error on the Inbox
      }
    },
  });
  protected readonly steps = computed(() =>
    this.prefs.hasValue() ? setupSteps(this.prefs.value()?.outside_channels) : [],
  );
  protected readonly visible = computed(
    () =>
      !this.hidden() &&
      this.prefs.hasValue() &&
      this.prefs.value()?.show_setup === true &&
      this.steps().length > 0,
  );

  protected async skip(): Promise<void> {
    this.busy.set(true);
    try {
      await this.api.dismissSetup();
      this.hidden.set(true);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
