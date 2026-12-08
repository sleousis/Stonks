import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, inject, signal } from '@angular/core';

/**
 * Online/offline state.
 *
 * Offline, the service worker still serves the app shell (never API data),
 * so the console opens; the shell then shows an offline notice and every
 * panel shows its own error state until the connection returns.
 *
 * New versions of the app: `AppUpdateService`.
 */
@Injectable({ providedIn: 'root' })
export class ConnectivityService {
  private readonly win = inject(DOCUMENT).defaultView;

  readonly online = signal(this.win?.navigator.onLine ?? true);

  constructor() {
    const set = () => this.online.set(this.win?.navigator.onLine ?? true);
    this.win?.addEventListener('online', set);
    this.win?.addEventListener('offline', set);
    inject(DestroyRef).onDestroy(() => {
      this.win?.removeEventListener('online', set);
      this.win?.removeEventListener('offline', set);
    });
  }
}
