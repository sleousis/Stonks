import { DestroyRef, Injectable, computed, inject, linkedSignal, signal } from '@angular/core';

import { AssistantService } from '../../../api/assistant.service';
import type { ChatPrefs, SendBlock, StatusPort } from '../contracts';
import { copy } from './copy';
import type { AssistantStatus } from './models';
import { personZone } from '../../../core/format/format';

const EVERY_MS = 15_000;
const HIDDEN_MS = 60_000;
const BACKOFF_MS = [15_000, 30_000, 60_000];
const CALL_LIMIT_MS = 10_000;

function epoch(iso: string | null | undefined): number | undefined {
  if (!iso) return undefined;
  const at = Date.parse(iso);
  return Number.isFinite(at) ? at : undefined;
}

/**
 * The assistant's status, kept fresh (STATUS_PORT, spec 9.9). It polls
 * every 15 s (60 s while the tab is hidden) and at once when the tab comes
 * back. A failed or hung call (given up after 10 s) counts as "model
 * offline" and backs off to 30 then 60 s, so a dead server never stalls the
 * page. While the model is offline Send stays disabled with the reason and
 * a countdown to the next check, and everything else keeps working
 * (CHAT-FAIL-2). The envelope and caps update within one poll (CHAT-SAFE-6).
 */
@Injectable()
export class StatusStore implements StatusPort {
  private readonly api = inject(AssistantService);

  readonly status = signal<AssistantStatus | null>(null);
  /** The last check failed or timed out (the server, not the model). */
  readonly unreachable = signal(false);
  /** When the next check runs (epoch ms). */
  readonly nextCheckAt = signal<number | null>(null);
  /** Ticks every second while a countdown is on screen. */
  private readonly now = signal(Date.now());
  /** The zone is the person's own, as on every page (REQ-ACCT-ID-9). */
  readonly prefs = linkedSignal<string, ChatPrefs>({
    source: personZone,
    computation: (timeZone, previous) => ({
      ...(previous?.value ?? { singleKeyShortcuts: true, locale: 'en-GB' }),
      timeZone,
    }),
  });

  private timer: ReturnType<typeof setTimeout> | null = null;
  private ticker: ReturnType<typeof setInterval> | null = null;
  private failures = 0;
  private running = false;
  private inFlight: Promise<void> | null = null;
  private readonly onVisible = () => {
    if (this.running && document.visibilityState !== 'hidden') void this.checkNow();
  };

  readonly sendBlock = computed<SendBlock | null>(() => {
    const s = this.status();
    if (this.unreachable() || (s && s.configured && !s.reachable)) {
      return { reason: 'model_offline', until: this.nextCheckAt() ?? undefined };
    }
    if (!s) return null;
    if (!s.configured) return { reason: 'not_configured' };
    if (s.remoteModel) return { reason: 'remote_model', text: s.remoteModel };
    if (s.envelope.mode === 'frozen') {
      return {
        reason: 'frozen',
        until: epoch(s.envelope.frozenUntil),
        text: s.envelope.reason ?? '',
      };
    }
    return null;
  });

  readonly visionAvailable = computed(() => this.status()?.capabilities.vision ?? false);
  readonly thinkingAvailable = computed(() => this.status()?.capabilities.thinking ?? false);
  readonly maxSteps = computed(() => this.status()?.maxSteps ?? 8);
  readonly envelopeResearchOnly = computed(() => {
    const s = this.status();
    if (!s) return true;
    return s.role === 'viewer' || s.envelope.mode !== 'can_suggest' || s.halts.length > 0;
  });
  readonly isAdmin = computed(() => this.status()?.isAdmin ?? false);
  /** Writing the journal needs a trader or an admin (CHAT-MSG-10). */
  readonly canWriteJournal = computed(() => {
    const role = this.status()?.role;
    return role === 'trader' || role === 'admin';
  });
  /** A halt covers you: the chat's mode stays at Research only (spec 5.5). */
  readonly halted = computed(() => (this.status()?.halts?.length ?? 0) > 0);
  /** A model load runs on the server since then (epoch ms): the chat says so (CHAT-STREAM-6). */
  readonly modelLoadingSince = computed(() => {
    const s = this.status();
    if (!s?.loading) return null;
    return (s.loadingSince && Date.parse(String(s.loadingSince))) || Date.now();
  });
  /** The model's usual load time (s), from the status check (CHAT-STREAM-6). */
  readonly modelLoadEstimateS = computed(() => this.status()?.loadEstimateSeconds ?? null);
  /** Seconds to the next check while the model is offline. */
  readonly secondsToRetry = computed(() => {
    const at = this.nextCheckAt();
    return at === null ? 0 : Math.max(0, Math.ceil((at - this.now()) / 1000));
  });
  /** C-SEND-5 with its live countdown, or null. */
  readonly offlineText = computed(() =>
    this.sendBlock()?.reason === 'model_offline' ? copy.modelOffline(this.secondsToRetry()) : null,
  );

  constructor() {
    inject(DestroyRef, { optional: true })?.onDestroy(() => this.stop());
  }

  start(): void {
    if (this.running) return;
    this.running = true;
    document.addEventListener('visibilitychange', this.onVisible);
    void this.checkNow();
  }

  stop(): void {
    this.running = false;
    document.removeEventListener('visibilitychange', this.onVisible);
    if (this.timer) clearTimeout(this.timer);
    if (this.ticker) clearInterval(this.ticker);
    this.timer = null;
    this.ticker = null;
  }

  /** Check now (Retry, a visible tab, a send refused as offline). */
  checkNow(): Promise<void> {
    this.inFlight ??= this.poll().finally(() => (this.inFlight = null));
    return this.inFlight;
  }

  private async poll(): Promise<void> {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    let limit: ReturnType<typeof setTimeout> | undefined;
    try {
      const next = await Promise.race([
        this.api.shellStatus(),
        new Promise<never>((_, reject) => {
          limit = setTimeout(() => reject(new Error('status timed out')), CALL_LIMIT_MS);
        }),
      ]);
      this.status.set(next);
      this.unreachable.set(false);
      this.failures = next.configured && !next.reachable ? this.failures + 1 : 0;
    } catch {
      this.unreachable.set(true);
      this.failures += 1;
    } finally {
      clearTimeout(limit);
    }
    if (!this.running) return;
    const hidden = typeof document !== 'undefined' && document.visibilityState === 'hidden';
    const blocked = this.unreachable();
    const wait = hidden
      ? HIDDEN_MS
      : blocked
        ? BACKOFF_MS[Math.min(this.failures - 1, BACKOFF_MS.length - 1)]
        : EVERY_MS;
    this.now.set(Date.now());
    this.nextCheckAt.set(Date.now() + wait);
    this.timer = setTimeout(() => void this.checkNow(), wait);
    this.syncTicker();
  }

  /** A one-second tick only while a countdown shows. */
  private syncTicker(): void {
    const need = this.sendBlock()?.reason === 'model_offline';
    if (need && !this.ticker) {
      this.ticker = setInterval(() => this.now.set(Date.now()), 1000);
    } else if (!need && this.ticker) {
      clearInterval(this.ticker);
      this.ticker = null;
    }
  }
}
