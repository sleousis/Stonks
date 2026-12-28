import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';

import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ConnectivityService } from '../../core/pwa/connectivity.service';

/**
 * Shown by the shell in place of the page while the browser is offline.
 * The service worker caches only the app shell, never API data, so there is
 * nothing trustworthy to show. The page waits out of sight and comes back as
 * soon as the connection does: as it was when someone worked on it, else
 * freshly loaded.
 */
@Component({
  selector: 'app-offline-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <section class="offline" aria-labelledby="offline-title">
      <svg viewBox="0 0 48 48" width="48" height="48" aria-hidden="true">
        <path
          d="M6 18a26 26 0 0 1 36 0M12 25a17 17 0 0 1 24 0M18 32a8 8 0 0 1 12 0"
          fill="none"
          stroke="currentColor"
          stroke-width="3"
          stroke-linecap="round"
        />
        <path d="M8 8l32 32" stroke="currentColor" stroke-width="3" stroke-linecap="round" />
      </svg>
      <h1 id="offline-title" tabindex="-1">{{ "You're offline" | t }}</h1>
      <p>
        {{
          'Figures and actions need the Stonks API. Nothing is shown from an old copy, so every number you see is current. This page comes back on its own when you reconnect, and what you typed on it is kept.'
            | t
        }}
      </p>
      <button type="button" class="btn btn-primary" (click)="retry()">{{ 'Try again' | t }}</button>
      <p class="still" role="status">{{ still() }}</p>
    </section>
  `,
  styles: `
    .offline {
      display: grid;
      justify-items: start;
      gap: var(--space-3);
      max-width: 34rem;
      margin: var(--space-7) auto;
      padding: var(--space-5);
      border: 1px solid var(--rule);
      border-left: 3px solid var(--warn);
      border-radius: var(--radius-md);
      background: var(--raise);
    }
    svg {
      color: var(--warn);
    }
    h1 {
      font-size: var(--text-xl);
    }
    p {
      color: var(--ink-2);
    }
    .still {
      font-size: var(--text-sm);
    }
  `,
})
export class OfflinePage {
  private readonly connectivity = inject(ConnectivityService);

  protected readonly still = signal('');

  protected retry(): void {
    if (!this.connectivity.look()) {
      this.still.set(t('Still offline. Check Wi-Fi or mobile data.'));
    }
  }
}
