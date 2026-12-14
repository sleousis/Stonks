import { ChangeDetectionStrategy, Component, inject } from '@angular/core';

import { TranslatePipe } from '../core/i18n/translate.pipe';
import { OpenedNoticeService } from '../core/notify/opened-notice.service';
import { DateTimePipe } from '../shared/format.pipes';

/**
 * What the notification that opened this page said, word for word, above
 * the page (REQ-UX-XAREA-2): the page then shows the same facts whichever
 * item it opens. It goes when it is closed or another page opens.
 */
@Component({
  selector: 'app-opened-notice',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DateTimePipe],
  template: `
    @if (opened.notice(); as n) {
      <aside class="notice" [attr.aria-label]="'From your notification' | t">
        <div class="text">
          <p class="title">{{ n.title }}</p>
          @if (n.message) {
            <p>{{ n.message }}</p>
          }
          <p class="when">{{ 'Sent {time}' | t: { time: n.created_at | dateTime } }}</p>
        </div>
        <button type="button" class="btn btn-compact" (click)="opened.close()">
          {{ 'Close' | t }}
        </button>
      </aside>
    }
  `,
  styles: `
    .notice {
      display: flex;
      align-items: start;
      justify-content: space-between;
      gap: var(--space-3);
      padding: var(--space-3) var(--gutter);
      border-bottom: 1px solid var(--rule);
      background: var(--raise);
      box-shadow: inset 3px 0 0 var(--accent);
      font-size: var(--text-md);
    }
    .text {
      min-width: 0;
      max-width: 90ch;
      overflow-wrap: anywhere;
    }
    p {
      margin: 0;
    }
    .title {
      font-weight: var(--weight-semibold);
    }
    .when {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .btn {
      flex: none;
    }
  `,
})
export class OpenedNotice {
  protected readonly opened = inject(OpenedNoticeService);
}
