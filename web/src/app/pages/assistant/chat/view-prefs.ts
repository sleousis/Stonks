import { Injectable, type Signal, computed, inject, signal } from '@angular/core';

import { SessionService } from '../../../core/auth/session.service';

interface Stored {
  verbose: boolean;
  planOpen: boolean;
}

const DEFAULTS: Stored = { verbose: false, planOpen: true };

/**
 * How much of the live work the transcript shows, kept per user in
 * localStorage (spec 4.1, the contract the composer lane calls):
 * `verbose` opens every thinking block and tool row (Alt+O, Ctrl+O on a Mac),
 * `planOpen` shows the plan card's rows or only its header.
 */
@Injectable({ providedIn: 'root' })
export class ViewPrefs {
  private readonly session = inject(SessionService, { optional: true });
  private readonly cache = signal<Record<string, Stored>>({});

  private user(): string {
    return this.session?.me()?.user_id ?? 'me';
  }

  private key(user: string): string {
    return `stonks.assistant.view.${user}`;
  }

  private read(user: string): Stored {
    const cached = this.cache()[user];
    if (cached) return cached;
    let stored = DEFAULTS;
    try {
      const raw = localStorage.getItem(this.key(user));
      if (raw) {
        const v = JSON.parse(raw) as Partial<Stored>;
        stored = {
          verbose: typeof v.verbose === 'boolean' ? v.verbose : DEFAULTS.verbose,
          planOpen: typeof v.planOpen === 'boolean' ? v.planOpen : DEFAULTS.planOpen,
        };
      }
    } catch {
      // Storage blocked: the defaults hold for this tab.
    }
    return stored;
  }

  private write(patch: Partial<Stored>): void {
    const user = this.user();
    const next = { ...this.read(user), ...patch };
    this.cache.update((c) => ({ ...c, [user]: next }));
    try {
      localStorage.setItem(this.key(user), JSON.stringify(next));
    } catch {
      // Storage full or blocked: the choice still holds for this tab.
    }
  }

  readonly verbose: Signal<boolean> = computed(() => this.read(this.user()).verbose);
  readonly planOpen: Signal<boolean> = computed(() => this.read(this.user()).planOpen);

  toggleVerbose(): void {
    this.write({ verbose: !this.verbose() });
  }

  togglePlan(): void {
    this.write({ planOpen: !this.planOpen() });
  }
}
