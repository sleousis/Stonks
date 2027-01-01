import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';

import {
  ASSISTANT_MODEL_EVENTS,
  AssistantModelsService,
  type ModelEventsHandle,
  type ModelStreamEvent,
} from '../../../api/assistant-models.service';
import type { ModelSlotView, SwitchView } from '../../../api/generated/types.gen';
import { ApiError } from '../../../core/http/api-error';
import { t } from '../../../core/i18n/translate';
import { readStored, stringCodec, writeStored } from '../../../core/storage/stored';
import {
  type ModelChoice,
  type ModelPort,
  type ModelSwitch,
  OPEN_PHASES,
  type SwitchPhase,
} from '../contracts';
import { MODEL_COPY, failureReason } from '../chat/model-copy';

/** When you last saw the model slot, for the away line (CHAT-MODEL-24). */
export const SEEN_KEY = 'stonks.assistant.model.seenAt';
/** Reconnect waits for the event stream, then every 30 s (CHAT-MODEL-23). */
export const RECONNECT_MS = [1_000, 3_000, 10_000, 30_000] as const;

const ms = (iso: string | null | undefined): number | null => {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isFinite(t) ? t : null;
};

/** The server's switch view in the chat's shape. */
export function toSwitch(v: SwitchView): ModelSwitch {
  const phases = (v.phases ?? {}) as Record<string, string>;
  return {
    id: v.id,
    reason: v.reason,
    mine: v.mine,
    fromModel: v.from_model ?? null,
    fromLabel: v.from_label ?? null,
    toModel: v.to_model ?? null,
    toLabel: v.to_label,
    status: v.status as SwitchPhase,
    createdAt: ms(v.created_at) ?? Date.now(),
    phaseStartedAt: ms(v.phase_started_at),
    loadStartedAt: ms(phases['loading']),
    finishedAt: ms(v.finished_at),
    estimateS: v.estimate_seconds ?? null,
    firstLoads: v.first_loads,
    slow: v.slow,
    queuePosition: v.queue_position ?? null,
    waitS: v.wait_seconds ?? null,
    waitingForOtherChat: v.waiting_for_other_chat,
    placement: v.placement ?? null,
    errorCode: v.error_code ?? null,
    error: v.error ?? null,
    notice: v.notice ?? null,
    retryAt: ms(v.retry_at),
    adminHint: v.admin_hint ?? null,
  };
}

export function toChoices(slot: ModelSlotView): ModelChoice[] {
  return slot.models.map((m) => ({
    id: m.id,
    label: m.label,
    hint: m.hint ?? '',
    state: m.state,
    stateText: m.state_text,
    estimateS: m.estimate_seconds ?? null,
    supportsThinking: m.supports_thinking,
    supportsVision: m.supports_vision,
    research: m.research,
    thinkingFirstAnswerS: m.thinking_first_answer_seconds ?? null,
  }));
}

/** The away line for switches of yours that ended since you last looked (CHAT-MODEL-24). */
export function awayLineFor(ended: readonly ModelSwitch[]): string | null {
  const last = ended.find((s) => s.mine && !OPEN_PHASES.includes(s.status));
  if (!last) return null;
  if (last.status === 'ready') return MODEL_COPY.awaySwitched(last.toLabel);
  if (last.status === 'failed' || last.status === 'interrupted')
    return MODEL_COPY.awayFailed(
      last.toLabel,
      last.status === 'interrupted'
        ? 'a restart interrupted it'
        : failureReason(last.errorCode, last.error),
    );
  return null;
}

/**
 * The model slot for the whole page (MODEL_PORT): the loaded model, each
 * model's state, and every switch phase from the server's event stream. A
 * dropped stream reconnects and reads the state again; it never cancels a
 * switch (CHAT-MODEL-23).
 */
@Injectable()
export class ModelSlotStore implements ModelPort {
  private readonly api = inject(AssistantModelsService);
  private readonly events = inject(ASSISTANT_MODEL_EVENTS);

  private readonly slot = signal<ModelSlotView | null>(null);
  private readonly latest = signal<ModelSwitch | null>(null);
  private readonly dismissed = signal<ReadonlySet<string>>(new Set());
  private readonly _away = signal<string | null>(null);
  private readonly _after = signal<Readonly<Record<string, string>>>({});
  private readonly _open = signal(0);
  private handle: ModelEventsHandle | null = null;
  private attempt = 0;
  /** The open switch whose end is being read. */
  private settling: string | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private disposed = false;

  readonly managed = computed(() => this.slot()?.managed ?? false);
  readonly models = computed<readonly ModelChoice[]>(() => {
    const s = this.slot();
    return s ? toChoices(s) : [];
  });
  readonly defaultId = computed(() => this.slot()?.default_model ?? this.models()[0]?.id ?? null);
  readonly loaded = computed(() => this.slot()?.loaded ?? null);
  readonly loadedLabel = computed(() => this.slot()?.loaded_label ?? null);
  readonly placement = computed(() => this.slot()?.placement ?? null);
  readonly othersUsing = computed(() => this.slot()?.others_using ?? false);
  readonly busyMessage = computed(() => this.slot()?.busy_message ?? null);
  readonly lockToDefault = computed(() => this.slot()?.lock_to_default ?? false);
  readonly thinkingAllowed = computed(() => this.slot()?.thinking_allowed ?? true);
  readonly awayLine = this._away.asReadonly();
  readonly afterAnswer = this._after.asReadonly();
  readonly openRequests = this._open.asReadonly();
  readonly current = computed<ModelSwitch | null>(() => {
    const sw = this.latest();
    if (!sw) return null;
    if (this.dismissed().has(sw.id) && !OPEN_PHASES.includes(sw.status)) return null;
    return sw;
  });

  constructor() {
    inject(DestroyRef).onDestroy(() => this.dispose());
  }

  /** Read the slot, then follow its events. Called by the page once it knows the assistant is set up. */
  async start(): Promise<void> {
    const seen = readStored(SEEN_KEY, stringCodec, null);
    // Listen first: a phase that comes while the slot is read is not missed.
    this.connect();
    await this.refresh();
    void this.readAway(seen);
  }

  async refresh(): Promise<void> {
    try {
      this.applySlot(await this.api.slot());
    } catch {
      // No slot (assistant off, server down): no picker, chats still work.
    }
  }

  private applySlot(slot: ModelSlotView): void {
    this.slot.set(slot);
    // The slot lists only a running switch, so this never loops back into refresh().
    if (slot.switching && OPEN_PHASES.includes(slot.switching.status as SwitchPhase))
      this.applySwitch(toSwitch(slot.switching));
    else void this.settle(slot);
  }

  /**
   * The slot runs no switch while the last one known here is still open: it
   * ended while the stream was down (CHAT-MODEL-23), or this slot was read
   * just before a pick. The server's record of that switch decides. Without it
   * the loaded model tells, so messages held for the switch never wait forever.
   */
  private async settle(slot: ModelSlotView): Promise<void> {
    const open = this.latest();
    if (!open || !OPEN_PHASES.includes(open.status) || this.settling === open.id) return;
    this.settling = open.id;
    let ended: ModelSwitch | undefined;
    try {
      const since = new Date((open.createdAt ?? Date.now()) - 1000).toISOString();
      ended = (await this.api.since(since)).map(toSwitch).find((s) => s.id === open.id);
    } catch {
      // The loaded model tells below.
    } finally {
      this.settling = null;
    }
    // The stream said more meanwhile.
    if (this.latest() !== open) return;
    this.applySwitch(
      ended ?? {
        ...open,
        status: slot.loaded === open.toModel ? 'ready' : 'failed',
        finishedAt: Date.now(),
      },
    );
  }

  private applySwitch(next: ModelSwitch): void {
    let sw = next;
    const prev = this.latest();
    // An ended switch of someone else never replaces your own result line.
    if (prev && prev.id !== sw.id && !OPEN_PHASES.includes(sw.status) && !sw.mine) {
      if (prev.mine && !OPEN_PHASES.includes(prev.status)) return;
    }
    // The server loads the default back after a failed load (CHAT-MODEL-15, -17): keep
    // the failure's sentence under that progress, so the reason never disappears.
    if (
      prev?.mine &&
      prev.status === 'failed' &&
      sw.reason === 'fallback' &&
      OPEN_PHASES.includes(sw.status) &&
      !sw.notice
    )
      sw = { ...sw, notice: prev.error };
    else if (prev && prev.id === sw.id && sw.reason === 'fallback' && !sw.notice && prev.notice)
      sw = { ...sw, notice: prev.notice };
    this.latest.set(sw);
    this.markSeen();
    if (!OPEN_PHASES.includes(sw.status)) void this.refresh();
  }

  private connect(): void {
    if (this.disposed) return;
    this.handle = this.events.open({
      event: (e) => this.onEvent(e),
      ended: () => this.reconnect(),
    });
  }

  private onEvent(e: ModelStreamEvent): void {
    this.attempt = 0;
    if (e.kind === 'slot') this.applySlot(e.slot);
    else if (e.kind === 'switch') this.applySwitch(toSwitch(e.switch));
  }

  private reconnect(): void {
    this.handle = null;
    if (this.disposed) return;
    const wait = RECONNECT_MS[Math.min(this.attempt, RECONNECT_MS.length - 1)];
    this.attempt += 1;
    this.timer = setTimeout(() => {
      this.timer = null;
      // Read the slot again as well, so a phase missed while away still shows.
      this.connect();
      void this.refresh();
    }, wait);
  }

  private async readAway(seen: string | null): Promise<void> {
    this.markSeen();
    if (!seen) return;
    try {
      const ended = (await this.api.since(seen)).map(toSwitch);
      const open = this.latest();
      if (open && OPEN_PHASES.includes(open.status)) return;
      this._away.set(awayLineFor(ended));
    } catch {
      // Best effort: no away line.
    }
  }

  private markSeen(): void {
    // Storage blocked: no away line next time.
    writeStored(SEEN_KEY, new Date().toISOString(), stringCodec);
  }

  setAfterAnswer(chatKey: string, modelId: string | null): void {
    this._after.update((m) => {
      const next = { ...m };
      if (modelId) next[chatKey] = modelId;
      else delete next[chatKey];
      return next;
    });
  }

  /** Warm a chat's model when it opens, if the slot is idle (CHAT-MODEL-27, CHAT-PERF-6). */
  warm(modelId: string | null): void {
    const id = modelId ?? this.defaultId();
    if (!this.managed() || !id || id === this.loaded()) return;
    void this.api.warm(id).catch(() => undefined);
  }

  requestOpen(): void {
    this._open.update((n) => n + 1);
  }

  async pick(modelId: string): Promise<ModelSwitch | null> {
    if (!this.managed()) return null;
    const open = this.latest();
    const running = open && OPEN_PHASES.includes(open.status);
    if (!running && this.loaded() === modelId) return null;
    this._away.set(null);
    try {
      const sw = toSwitch(await this.api.switchTo(modelId));
      this.applySwitch(sw);
      return sw;
    } catch (e) {
      const label = this.models().find((m) => m.id === modelId)?.label ?? modelId;
      const failed: ModelSwitch = {
        id: `refused-${Date.now()}`,
        reason: 'pick',
        mine: true,
        fromModel: this.loaded(),
        fromLabel: this.loadedLabel(),
        toModel: modelId,
        toLabel: label,
        status: 'failed',
        createdAt: Date.now(),
        phaseStartedAt: null,
        loadStartedAt: null,
        finishedAt: Date.now(),
        estimateS: null,
        firstLoads: false,
        slow: false,
        queuePosition: null,
        waitS: null,
        waitingForOtherChat: false,
        placement: null,
        errorCode: e instanceof ApiError ? e.code : null,
        error: e instanceof ApiError ? e.message : t('Could not switch the model. Try again.'),
        notice: null,
        retryAt: null,
        adminHint: null,
      };
      this.latest.set(failed);
      return failed;
    }
  }

  async cancel(switchId: string): Promise<void> {
    try {
      this.applySwitch(toSwitch(await this.api.cancel(switchId)));
    } catch {
      await this.refresh();
    }
  }

  async retry(switchId: string): Promise<void> {
    const sw = this.latest();
    if (sw && sw.id === switchId && sw.id.startsWith('refused-') && sw.toModel) {
      await this.pick(sw.toModel);
      return;
    }
    try {
      this.applySwitch(toSwitch(await this.api.retry(switchId)));
    } catch {
      if (sw?.toModel) await this.pick(sw.toModel);
    }
  }

  dismiss(switchId: string): void {
    this.dismissed.update((s) => new Set([...s, switchId]));
  }

  dismissAway(): void {
    this._away.set(null);
  }

  dispose(): void {
    this.disposed = true;
    this.handle?.close();
    if (this.timer) clearTimeout(this.timer);
  }
}
