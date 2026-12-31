import { Injectable, computed, effect, inject, signal, untracked } from '@angular/core';

import { FeaturesService } from '../../api/features.service';
import { SessionService } from '../auth/session.service';

/**
 * Features that are off out of the box, so the nav hides them until they are on:
 * - `assistant`: the server has a model to talk to;
 * - `options`: option chains are stored (options research, Phase 17);
 * - `intraday`: a portfolio trades during the day, or the engine has run (admins);
 * - `models`: a strategy that learns from data has a new fit waiting (admins).
 */
export type Feature = 'assistant' | 'options' | 'intraday' | 'models';

/**
 * Which optional features this server has on (F42, AO-11). Read once after
 * sign-in. Until the answer arrives, and when a read fails, a feature
 * counts as on: hiding a page someone uses is worse than showing one that
 * says it is off.
 */
@Injectable({ providedIn: 'root' })
export class FeatureFlagsService {
  private readonly session = inject(SessionService);
  private readonly api = inject(FeaturesService);

  private readonly flags = signal<Partial<Record<Feature, boolean>>>({});
  private loadedFor: string | null = null;

  constructor() {
    effect(() => {
      // Not before the API answers (a first password waits to be replaced),
      // and never for a deputy, who has no nav and may not read any of this
      // (REQ-OPS-ABS-2).
      const me = this.session.canRead() ? this.session.me() : null;
      const id = me && me.role !== 'deputy' ? me.user_id : null;
      untracked(() => {
        if (!id) {
          this.loadedFor = null;
          this.flags.set({});
          return;
        }
        if (id === this.loadedFor) return;
        this.loadedFor = id;
        void this.load();
      });
    });
  }

  /** True unless the server said the feature is off. Reactive. */
  on(feature: Feature): boolean {
    return this.flags()[feature] !== false;
  }

  /** The server said so: the assistant has no model to talk to. */
  readonly assistantOff = computed(() => this.flags().assistant === false);

  private async load(): Promise<void> {
    const admin = untracked(() => this.session.isAdmin());
    await Promise.all([
      this.read('assistant', () => this.api.assistant()),
      this.read('options', () => this.api.options()),
      admin ? this.read('intraday', () => this.api.intraday()) : null,
      admin ? this.read('models', () => this.api.models()) : null,
    ]);
  }

  private async read(feature: Feature, check: () => Promise<boolean>): Promise<void> {
    try {
      const on = await check();
      this.flags.update((f) => ({ ...f, [feature]: on }));
    } catch {
      // Unknown: keep the item.
    }
  }
}
