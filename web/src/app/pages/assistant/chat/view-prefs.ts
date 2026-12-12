import { Injectable, type Signal, computed, inject, signal } from '@angular/core';

import { SessionService } from '../../../core/auth/session.service';
import { jsonCodec, readStored, writeStored } from '../../../core/storage/stored';

interface Stored {
  verbose: boolean;
  planOpen: boolean;
}

const DEFAULTS: Stored = { verbose: false, planOpen: true };

const PREFS = jsonCodec<Stored>((raw) => {
  if (!raw || typeof raw !== 'object') return undefined;
  const v = raw as Partial<Stored>;
  return {
    verbose: typeof v.verbose === 'boolean' ? v.verbose : DEFAULTS.verbose,
    planOpen: typeof v.planOpen === 'boolean' ? v.planOpen : DEFAULTS.planOpen,
  };
});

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
    // Storage blocked: the defaults hold for this tab.
    return readStored(this.key(user), PREFS, DEFAULTS);
  }

  private write(patch: Partial<Stored>): void {
    const user = this.user();
    const next = { ...this.read(user), ...patch };
    this.cache.update((c) => ({ ...c, [user]: next }));
    // Storage full or blocked: the choice still holds for this tab.
    writeStored(this.key(user), next, PREFS);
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
