import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';

import type { OutsideChannelView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { channelLabel } from '../channel-labels';

/**
 * Whether this server can send on `channel`. True while the server has not
 * said, so a slow or failed read never takes a working control away.
 */
export function canSend(
  outside: readonly OutsideChannelView[] | null | undefined,
  channel: string,
): boolean {
  return outside?.find((c) => c.channel === channel)?.available ?? true;
}

/**
 * The first line on where alerts reach you (REQ-NOTIF-PREF-14, -16): which
 * of push, email and Telegram this server cannot send on, before any control
 * for them. Only an admin can act on the setting names, so only an admin
 * reads them. Shows nothing while every channel works.
 */
@Component({
  selector: 'app-outside-channels',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (missing().length) {
      <div class="callout" role="note" data-testid="outside-channels">
        <p class="callout-title">
          @if (inboxOnly()) {
            {{ 'Alerts show in your Inbox only' | t }}
          } @else {
            {{ 'Not set up on this server: {channels}' | t: { channels: names() } }}
          }
        </p>
        @if (inboxOnly()) {
          <p>
            {{
              'Push, email and Telegram are not set up on this server. A webhook of your own still works, under More channels.'
                | t
            }}
          </p>
        }
        @if (isAdmin()) {
          <p>{{ 'To turn them on, set these on the server and restart it:' | t }}</p>
          <ul class="needs">
            @for (n of missing(); track n.channel) {
              <li>
                {{ label(n.channel) }}: <code class="num">{{ n.needs }}</code>
              </li>
            }
          </ul>
        } @else {
          <p>{{ 'An admin can set them up.' | t }}</p>
        }
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .needs {
      margin: var(--space-1) 0 0;
      padding-left: var(--space-5);
    }
    /* The names are longer than a phone is wide. */
    .needs code {
      overflow-wrap: anywhere;
      white-space: normal;
    }
  `,
})
export class OutsideChannels {
  private readonly session = inject(SessionService);
  /** What the server said about push, email and Telegram. */
  readonly channels = input<readonly OutsideChannelView[] | null | undefined>([]);

  protected readonly missing = computed(() => (this.channels() ?? []).filter((c) => !c.available));
  protected readonly inboxOnly = computed(
    () => this.missing().length > 0 && this.missing().length === (this.channels() ?? []).length,
  );
  protected readonly names = computed(() =>
    this.missing()
      .map((c) => channelLabel(c.channel))
      .join(', '),
  );
  protected readonly isAdmin = computed(() => this.session.isAdmin());
  protected readonly label = channelLabel;
}
