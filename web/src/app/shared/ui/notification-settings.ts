import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  effect,
  inject,
  input,
  output,
} from '@angular/core';

import {
  NotificationPermissionService,
  OTHER_WAYS,
} from '../../core/pwa/notification-permission.service';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { StatusPill } from './status-pill';
import { BusyButton } from './busy-button';

/**
 * Settings panel: opt in to notifications on this device. The browser's
 * permission prompt appears only after the trader presses the button.
 */
@Component({
  selector: 'app-notification-settings',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, StatusPill, TranslatePipe],
  template: `
    <section class="panel" aria-labelledby="notify-title">
      <div class="panel-head">
        <h3 id="notify-title">{{ title() | t }}</h3>
        <app-status-pill [status]="pill().status" [tone]="pill().tone" [label]="pill().label" />
      </div>
      <div class="panel-body">
        <p class="lead">
          {{
            'Get signals, fills and risk alerts on this device, even when the console is closed. Messages carry no amounts or holdings. Details open in the console.'
              | t
          }}
        </p>

        @switch (svc.state()) {
          @case ('unsupported') {
            <p class="note warn">
              {{ 'This browser cannot show notifications. Try Chrome, Edge or Firefox.' | t }}
            </p>
          }
          @case ('install-first') {
            <p class="note warn">
              {{
                'On iPhone and iPad, notifications only reach the installed app. In Safari, tap Share, then'
                  | t
              }}
              <strong>{{ 'Add to Home Screen' | t }}</strong>{{
                ', open Stonks from there and come back here.' | t
              }}
            </p>
          }
          @case ('denied') {
            <p class="note warn">
              {{
                "Notifications are blocked for this site. Allow them in your browser's site settings, then reload this page."
                  | t
              }}
            </p>
            <p class="hint unblock">{{ svc.unblockHint() }}</p>
            <p class="note" data-testid="other-ways">{{ otherWays | t }}</p>
          }
          @default {
            @switch (svc.push()) {
              @case ('on') {
                <p class="note ok">{{ 'This device gets notifications.' | t }}</p>
                <button type="button" class="btn" [appBusy]="svc.busy()" (click)="svc.disable()">
                  {{ 'Turn off on this device' | t }}
                </button>
              }
              @case ('waiting-for-server') {
                <p class="note">
                  {{
                    'Allowed. Delivery starts once the server supports push; nothing else to do here.'
                      | t
                  }}
                </p>
              }
              @case ('no-worker') {
                <p class="note">
                  {{
                    'Allowed. Delivery needs the installed console (production build), not the dev server.'
                      | t
                  }}
                </p>
              }
              @default {
                @if (svc.revoked()) {
                  <p class="note warn">
                    {{
                      'Notifications stopped reaching this device. Turn them on again with one tap.'
                        | t
                    }}
                  </p>
                  <button
                    type="button"
                    class="btn btn-primary"
                    [appBusy]="svc.busy()"
                    (click)="svc.resubscribe()"
                  >
                    {{ 'Turn on again' | t }}
                  </button>
                } @else {
                  <button
                    type="button"
                    class="btn btn-primary"
                    [appBusy]="svc.busy()"
                    (click)="svc.enable()"
                  >
                    {{ svc.busy() ? ('Asking…' | t) : ('Turn on notifications' | t) }}
                  </button>
                  <p class="hint">{{ 'Your browser will ask to confirm.' | t }}</p>
                }
              }
            }
          }
        }
        @if (svc.error(); as err) {
          <p class="note error" role="alert">{{ err | t }}</p>
        }
      </div>
    </section>
  `,
  styles: `
    :host {
      display: block;
    }
    .panel-body {
      display: grid;
      justify-items: start;
      gap: var(--space-3);
    }
    .lead {
      color: var(--ink-2);
      max-width: var(--measure);
    }
    /* Notes carry their tone as a tint with a hairline all round. */
    .note {
      padding: var(--space-2) var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-sheet);
      background: var(--sunk);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .note.ok {
      border-color: color-mix(in srgb, var(--up) 45%, transparent);
      background: var(--up-soft);
      color: var(--ink);
    }
    .note.warn {
      border-color: color-mix(in srgb, var(--warn) 45%, transparent);
      background: var(--warn-soft);
      color: var(--ink);
    }
    .note.error {
      border-color: color-mix(in srgb, var(--down) 45%, transparent);
      background: var(--down-soft);
      color: var(--ink);
    }
    .hint {
      margin-top: calc(-1 * var(--space-2));
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .hint.unblock {
      max-width: var(--measure);
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
  `,
})
export class NotificationSettings implements OnInit {
  /** The panel's title ("This device" in the setup guide). */
  readonly title = input(msg('Push on this device'));
  /** Push just came on for this device (the setup guide ticks its step). */
  readonly turnedOn = output<void>();
  protected readonly svc = inject(NotificationPermissionService);
  protected readonly otherWays = OTHER_WAYS;

  constructor() {
    let before: string | null = null;
    effect(() => {
      const now = this.svc.push();
      if (now === 'on' && before !== null && before !== 'on') this.turnedOn.emit();
      before = now;
    });
  }

  protected readonly pill = computed(() => {
    const state = this.svc.state();
    if (state === 'granted' && this.svc.push() === 'on') {
      return { status: 'ok', tone: 'positive' as const, label: msg('On') };
    }
    if (state === 'granted')
      return { status: 'info', tone: 'info' as const, label: msg('Allowed') };
    if (state === 'denied')
      return { status: 'error', tone: 'negative' as const, label: msg('Blocked') };
    return { status: 'disabled', tone: 'neutral' as const, label: msg('Off') };
  });

  ngOnInit(): void {
    void this.svc.refresh();
  }
}
