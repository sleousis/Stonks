import { ChangeDetectionStrategy, Component, inject, resource } from '@angular/core';

import { NotificationsService } from '../../api/notifications.service';
import { formatAgo, formatDateTime } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { channelLabel } from '../../shared/channel-labels';
import { ErrorState, LoadingState } from '../../shared/ui/states';

/**
 * Alert settings: per channel that has sent you anything, when the last
 * alert went and when one last failed, with the reason in plain words
 * (REQ-NOTIF-OPS-4). The raw error stays with the admins.
 */
@Component({
  selector: 'app-channel-health',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, ErrorState, LoadingState],
  template: `
    <section class="panel" aria-labelledby="health-title">
      <div class="panel-head">
        <h3 id="health-title">{{ 'Last deliveries' | t }}</h3>
      </div>
      <div class="panel-body body">
        @if (health.error(); as err) {
          <app-error-state
            [title]="'Could not read your last deliveries' | t"
            [error]="err"
            (retry)="health.reload()"
          />
        } @else if (!health.hasValue()) {
          <app-loading-state [label]="'Loading your last deliveries' | t" [rows]="2" />
        } @else if (health.value().length === 0) {
          <p class="hint">{{ 'Nothing has been sent to you outside the Inbox yet.' | t }}</p>
        } @else {
          <ul class="list">
            @for (h of health.value(); track h.channel) {
              <li data-testid="channel-health">
                <span class="name">{{ label(h.channel) }}</span>
                <span class="line">
                  @if (h.last_sent_at; as sent) {
                    <span [title]="exact(sent)">{{
                      'Last sent {ago}' | t: { ago: ago(sent) }
                    }}</span>
                  } @else {
                    <span>{{ 'Nothing sent yet' | t }}</span>
                  }
                </span>
                @if (h.last_failed_at; as failed) {
                  <span class="line failed">
                    <span [title]="exact(failed)">{{
                      'Last failed {ago}' | t: { ago: ago(failed) }
                    }}</span>
                    @if (h.last_failed_reason; as why) {
                      <span>: {{ why | t }}</span>
                    }
                  </span>
                }
              </li>
            }
          </ul>
        }
      </div>
    </section>
  `,
  styles: `
    .body {
      display: grid;
      gap: var(--space-2);
    }
    .hint {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .list {
      display: grid;
      gap: var(--space-3);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: grid;
      gap: 2px;
      font-size: var(--text-sm);
    }
    .name {
      font-weight: var(--weight-semibold);
    }
    .line {
      color: var(--ink-2);
    }
    .failed {
      color: var(--down);
    }
  `,
})
export class ChannelHealth {
  private readonly api = inject(NotificationsService);
  protected readonly health = resource({ loader: () => this.api.channelHealth() });
  protected readonly label = channelLabel;

  protected ago(value: string): string {
    return formatAgo(value);
  }

  protected exact(value: string): string {
    return formatDateTime(value);
  }
}
