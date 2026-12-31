import { Injectable, InjectionToken, inject } from '@angular/core';

import { AuthTokenService } from '../core/auth/auth-token.service';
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

/** The event stream over fetch. Reconnecting is the store's job. */
export class FetchModelEvents implements ModelEventsPort {
  constructor(
    private readonly fetchImpl: typeof fetch,
    private readonly token: () => string | null,
  ) {}

  open(handlers: { event(e: ModelStreamEvent): void; ended(): void }): ModelEventsHandle {
    const abort = new AbortController();
    let closed = false;
    const end = () => {
      if (!closed) {
        closed = true;
        handlers.ended();
      }
    };
    const headers: Record<string, string> = { Accept: 'text/event-stream' };
    const token = this.token();
    if (token) headers['Authorization'] = `Bearer ${token}`;
    void (async () => {
      try {
        const response = await this.fetchImpl('/api/assistant/model/events', {
          headers,
          credentials: 'same-origin',
          signal: abort.signal,
          cache: 'no-store',
        });
        if (!response.ok || !response.body) {
          end();
          return;
        }
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        for (;;) {
          const { done, value } = await reader.read();
          if (done || closed) break;
          buffer += decoder.decode(value, { stream: true });
          const parsed = parseSse(buffer);
          buffer = parsed.rest;
          for (const raw of parsed.events) {
            try {
              const e = JSON.parse(raw.data) as ModelStreamEvent;
              if (e && typeof e === 'object' && 'kind' in e && !closed) handlers.event(e);
            } catch {
              // Not JSON: skip it.
            }
          }
        }
        end();
      } catch {
        end();
      }
    })();
    return {
      close: () => {
        closed = true;
        abort.abort();
      },
    };
  }
}

export const ASSISTANT_MODEL_EVENTS = new InjectionToken<ModelEventsPort>(
  'ASSISTANT_MODEL_EVENTS',
  {
    providedIn: 'root',
    factory: () => {
      const tokens = inject(AuthTokenService);
      return new FetchModelEvents(inject(ASSISTANT_FETCH), () => tokens.token());
    },
  },
);
