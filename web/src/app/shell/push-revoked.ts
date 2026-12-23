import { ChangeDetectionStrategy, Component, OnInit, inject } from '@angular/core';

import { TranslatePipe } from '../core/i18n/translate.pipe';
import { NotificationPermissionService } from '../core/pwa/notification-permission.service';

/**
 * On each visit, checks this browser's push subscription without a prompt
 * (a new server key moves it at once). When the server turned this device
 * off (push said it is gone, or deliveries kept failing), one line offers
 * to turn notifications on again with one tap (REQ-NOTIF-PUSH-11).
 */
@Component({
  selector: 'app-push-revoked',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (svc.revoked() && svc.push() !== 'on') {
      <p class="notice" role="status" data-notice="push-revoked">
        <span>{{ 'Notifications stopped reaching this device.' | t }}</span>
        <button
          type="button"
          class="btn btn-compact"
          [disabled]="svc.busy()"
          (click)="svc.resubscribe()"
        >
          {{ 'Turn on again' | t }}
        </button>
      </p>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .notice {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-2);
      margin: 0;
      padding: var(--space-2) var(--gutter);
      border-bottom: 1px solid var(--rule);
      background: var(--warn-soft);
      color: var(--ink);
      font-size: var(--text-md);
    }
    .btn {
      min-height: 44px;
    }
  `,
})
export class PushRevoked implements OnInit {
  protected readonly svc = inject(NotificationPermissionService);

  ngOnInit(): void {
    void this.svc.refresh();
  }
}
