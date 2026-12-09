import { InjectionToken, inject } from '@angular/core';

import { AuthTokenService } from '../core/auth/auth-token.service';
import type { AssistantStreamEvent } from './assistant-events';
import { ASSISTANT_FETCH } from './assistant.service';

/**
 * Why one stream connection ended. `closed` is a clean end of the body (the
 * server closed it), `network` a failed read; neither stops the turn.
 */
export type StreamFailure =
  'unauthorized' | 'not_found' | 'too_many' | 'network' | 'server' | 'closed';

export interface StreamHandlers {
  /** Every parsed event, in arrival order (seq from the event or its SSE id). */
  event(e: AssistantStreamEvent): void;
  /**
   * Any bytes arrived: an event, a heartbeat or an SSE comment. The session's
   * watchdog reads this as "the stream is alive" (spec 4.6, P49).
   */
  frame?(at: number): void;
  /** The response arrived and is streaming. */
  open?(): void;
  /** The stream ended or failed. Never called after `close()`. */
  ended(failure: StreamFailure | null): void;
}

export interface StreamHandle {
  /** Closes this client's stream only. It never stops the turn (spec D3). */
  close(): void;
}

/** The seam the chat session reads events through; tests swap in a FakeStream. */
export interface AssistantStreamPort {
  open(conversationId: string, lastSeq: number, handlers: StreamHandlers): StreamHandle;
}

/** Split an SSE body into events. Returns the parsed events and the unparsed tail. */
export function parseSse(buffer: string): {
  events: { id: string | null; data: string }[];
  rest: string;
} {
  const events: { id: string | null; data: string }[] = [];
  const normalized = buffer.replace(/\r\n?/g, '\n');
  const parts = normalized.split('\n\n');
  const rest = parts.pop() ?? '';
  for (const part of parts) {
    let id: string | null = null;
    const data: string[] = [];
    for (const line of part.split('\n')) {
      if (!line || line.startsWith(':')) continue;
      const colon = line.indexOf(':');
      const field = colon < 0 ? line : line.slice(0, colon);
      const value = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '');
      if (field === 'id') id = value;
      else if (field === 'data') data.push(value);
    }
    if (data.length) events.push({ id, data: data.join('\n') });
  }
  return { events, rest };
}

/** One SSE event as a typed event, or null when it is not one we know how to read. */
export function toEvent(raw: { id: string | null; data: string }): AssistantStreamEvent | null {
  let value: unknown;
  try {
    value = JSON.parse(raw.data);
  } catch {
    return null;
  }
  if (typeof value !== 'object' || value === null) return null;
  const e = value as { type?: unknown; seq?: unknown };
  if (typeof e.type !== 'string') return null;
  if (typeof e.seq !== 'number') {
    const n = raw.id === null ? NaN : Number(raw.id);
    (e as { seq: number }).seq = Number.isFinite(n) ? n : 0;
  }
  return value as AssistantStreamEvent;
}

function failureOf(status: number): StreamFailure {
  if (status === 401 || status === 403) return 'unauthorized';
  if (status === 404) return 'not_found';
  if (status === 429) return 'too_many';
  return 'server';
}

/**
 * `GET /api/assistant/conversations/{id}/events` over fetch, resuming with
 * `Last-Event-ID` (CHAT-FAIL-4). Reconnecting is the session's job; this
 * only reads one connection.
 */
export class FetchAssistantStream implements AssistantStreamPort {
  constructor(
    private readonly fetchImpl: typeof fetch,
    private readonly token: () => string | null,
  ) {}

  open(conversationId: string, lastSeq: number, handlers: StreamHandlers): StreamHandle {
    const abort = new AbortController();
    let closed = false;
    const end = (failure: StreamFailure | null) => {
      if (!closed) {
        closed = true;
        handlers.ended(failure);
      }
    };
    const headers: Record<string, string> = {
      Accept: 'text/event-stream',
      // The service worker's "assistant-chats" data group matches this URL and its
      // freshness strategy waits for cache.put to read the whole body. A stream
      // never ends, so the page never got the response (incident 2026-12-08 21:03).
      'ngsw-bypass': 'true',
    };
    // Always send the position, 0 included: with none the server sends only events after it
    // subscribed, and a new chat's first turn can run before that (its answer was lost).
    headers['Last-Event-ID'] = String(Math.max(0, Math.floor(lastSeq)));
    const token = this.token();
    if (token) headers['Authorization'] = `Bearer ${token}`;
    const url = `/api/assistant/conversations/${encodeURIComponent(conversationId)}/events`;
    void (async () => {
      try {
        const response = await this.fetchImpl(url, {
          headers,
          credentials: 'same-origin',
          signal: abort.signal,
          cache: 'no-store',
        });
        if (!response.ok || !response.body) {
          end(response.ok ? 'network' : failureOf(response.status));
          return;
        }
        handlers.open?.();
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        for (;;) {
          const { done, value } = await reader.read();
          if (closed) break;
          if (done) {
            end('closed');
            return;
          }
          handlers.frame?.(Date.now());
          buffer += decoder.decode(value, { stream: true });
          const parsed = parseSse(buffer);
          buffer = parsed.rest;
          for (const raw of parsed.events) {
            const event = toEvent(raw);
            if (event && !closed) handlers.event(event);
          }
        }
        end('network');
      } catch {
        end('network');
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

export const ASSISTANT_STREAM = new InjectionToken<AssistantStreamPort>('ASSISTANT_STREAM', {
  providedIn: 'root',
  factory: () => {
    const tokens = inject(AuthTokenService);
    return new FetchAssistantStream(inject(ASSISTANT_FETCH), () => tokens.token());
  },
});
