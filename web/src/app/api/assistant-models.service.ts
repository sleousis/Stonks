import { Injectable, InjectionToken, inject } from '@angular/core';

import { AuthTokenService } from '../core/auth/auth-token.service';
import { SessionService } from '../core/auth/session.service';
import {
  CONSOLE_CHANNEL,
  CONSOLE_LOCKS,
  type ChannelLike,
  type LocksLike,
} from '../core/live/console-events.service';
import { streamText } from '../core/live/event-stream';
import { openShared } from '../core/live/shared-stream';
import { unwrap } from './api-call';
import { parseSse } from './assistant-stream';
import { ASSISTANT_FETCH } from './assistant.service';
import {
  cancelAssistantModelSwitch,
  warmAssistantModelSlot,
  getAssistantModelSlot,
  listAssistantModelSwitches,
  retryAssistantModelSwitch,
  switchAssistantModel,
} from './generated/sdk/assistant.gen';
import type { ModelSlotView, SwitchView } from './generated/types.gen';

/**
 * The shared model slot (docs/assistant.md, Model switching): which model is
 * loaded, each model's state for the picker, and switches with their phases.
 */
@Injectable({ providedIn: 'root' })
export class AssistantModelsService {
  slot(): Promise<ModelSlotView> {
    return unwrap(getAssistantModelSlot());
  }

  switchTo(model: string): Promise<SwitchView> {
    return unwrap(switchAssistantModel({ body: { model } }));
  }

  cancel(switchId: string): Promise<SwitchView> {
    return unwrap(cancelAssistantModelSwitch({ path: { switch_id: switchId } }));
  }

  retry(switchId: string): Promise<SwitchView> {
    return unwrap(retryAssistantModelSwitch({ path: { switch_id: switchId } }));
  }

  /** Load a chat's model only when the slot is idle (CHAT-MODEL-27). */
  warm(model: string): Promise<unknown> {
    return unwrap(warmAssistantModelSlot({ body: { model } }));
  }

  /** Your switches since a time, newest first (CHAT-MODEL-24). */
  async since(at: string): Promise<SwitchView[]> {
    const page = await unwrap(listAssistantModelSwitches({ query: { since: at, limit: 5 } }));
    return [...page.items];
  }
}

/** One event of `GET /api/assistant/model/events`. */
export type ModelStreamEvent =
  | { kind: 'slot'; slot: ModelSlotView }
  | { kind: 'switch'; switch: SwitchView }
  | { kind: 'keepalive' };

export interface ModelEventsHandle {
  close(): void;
}

/** The seam the model store reads switch phases through; tests swap in a fake. */
export interface ModelEventsPort {
  open(handlers: { event(e: ModelStreamEvent): void; ended(): void }): ModelEventsHandle;
}

/** How the tabs of this browser share one stream; without it a tab reads its own. */
export interface ModelEventsShare {
  /** Whose events they are: a tab signed in as someone else has its own stream. */
  person: () => string | null;
  channel: (name: string) => ChannelLike | null;
  locks: LocksLike | null;
}

/** The event stream over fetch, one per browser. Reconnecting is the store's job. */
export class FetchModelEvents implements ModelEventsPort {
  constructor(
    private readonly fetchImpl: typeof fetch,
    private readonly token: () => string | null,
    private readonly share: ModelEventsShare | null = null,
  ) {}

  open(handlers: { event(e: ModelStreamEvent): void; ended(): void }): ModelEventsHandle {
    const person = this.share?.person() ?? null;
    return openShared(
      `stonks.model-events.${person ?? ''}`,
      (name) => this.share?.channel(name) ?? null,
      person ? (this.share?.locks ?? null) : null,
      (signal, event) => this.read(signal, event),
      handlers,
    );
  }

  private async read(outer: AbortSignal, event: (e: ModelStreamEvent) => void): Promise<void> {
    const headers: Record<string, string> = { Accept: 'text/event-stream' };
    const token = this.token();
    if (token) headers['Authorization'] = `Bearer ${token}`;
    const text = streamText(
      (signal) =>
        this.fetchImpl('/api/assistant/model/events', {
          headers,
          credentials: 'same-origin',
          signal,
          cache: 'no-store',
        }),
      outer,
    );
    let buffer = '';
    for await (const piece of text) {
      const parsed = parseSse(buffer + piece);
      buffer = parsed.rest;
      for (const raw of parsed.events) {
        const e = modelEvent(raw.data);
        if (e) event(e);
      }
    }
  }
}

/** One event, or null when it is not one we know how to read. */
function modelEvent(data: string): ModelStreamEvent | null {
  try {
    const e = JSON.parse(data) as ModelStreamEvent;
    return e && typeof e === 'object' && 'kind' in e ? e : null;
  } catch {
    return null;
  }
}

export const ASSISTANT_MODEL_EVENTS = new InjectionToken<ModelEventsPort>(
  'ASSISTANT_MODEL_EVENTS',
  {
    providedIn: 'root',
    factory: () => {
      const tokens = inject(AuthTokenService);
      const session = inject(SessionService);
      return new FetchModelEvents(inject(ASSISTANT_FETCH), () => tokens.token(), {
        person: () => session.me()?.user_id ?? null,
        channel: inject(CONSOLE_CHANNEL),
        locks: inject(CONSOLE_LOCKS),
      });
    },
  },
);
