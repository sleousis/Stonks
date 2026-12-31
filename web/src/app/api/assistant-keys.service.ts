import { Injectable } from '@angular/core';

import { unwrap } from './api-call';
import type { ChatMode } from './assistant-events';
import { client } from './generated/client.gen';
import { searchAssistantMentions } from './generated/sdk/assistant.gen';

/** One prompt you sent before (GET /assistant/prompt-history). */
export interface PromptHistoryItem {
  text: string;
  conversationId: string | null;
  title?: string | null;
  sentAt: string | number;
}

export interface MentionItem {
  kind: string;
  id: string;
  label: string;
}

const BEARER = [{ scheme: 'bearer' as const, type: 'http' as const }];
const JSON_HEADERS = { 'Content-Type': 'application/json' };

/**
 * The routes the composer's keys use (spec 3.5): chat mode, send-now
 * delivery, prompt history, side questions and summaries from a message.
 * They go through the generated client's transport with the same sign-in, so
 * a reply is unwrapped like every other call. Where the server has no route
 * yet the caller gets an ApiError and says so; nothing here guesses.
 */
@Injectable({ providedIn: 'root' })
export class AssistantKeysService {
  setMode(conversationId: string, mode: ChatMode) {
    return unwrap(
      client.patch({
        security: BEARER,
        url: '/api/assistant/conversations/{conversation_id}',
        path: { conversation_id: conversationId },
        body: { mode },
        headers: JSON_HEADERS,
      }),
    );
  }

  /** The older switch, for a server that does not know `mode` yet. */
  setAskBeforeChange(conversationId: string, askBeforeChange: boolean) {
    return unwrap(
      client.patch({
        security: BEARER,
        url: '/api/assistant/conversations/{conversation_id}',
        path: { conversation_id: conversationId },
        body: { askBeforeChange },
        headers: JSON_HEADERS,
      }),
    );
  }

  async promptHistory(query: {
    q?: string;
    scope: 'chat' | 'all';
    conversationId?: string | null;
    limit?: number;
  }): Promise<PromptHistoryItem[]> {
    const data = await unwrap(
      client.get({
        security: BEARER,
        url: '/api/assistant/prompt-history',
        query: {
          q: query.q ?? '',
          scope: query.scope,
          ...(query.conversationId ? { conversationId: query.conversationId } : {}),
          limit: query.limit ?? 100,
        },
      }),
    );
    const items = Array.isArray(data)
      ? data
      : ((data as { items?: unknown[] } | undefined)?.items ?? []);
    return items as PromptHistoryItem[];
  }

  /** A side question answered from the chat's context, not saved. */
  btw(conversationId: string, text: string): Promise<{ text?: string; waiting?: boolean }> {
    return unwrap(
      client.post({
        security: BEARER,
        url: '/api/assistant/conversations/{conversation_id}/btw',
        path: { conversation_id: conversationId },
        body: { text },
        headers: JSON_HEADERS,
      }),
    ) as Promise<{ text?: string; waiting?: boolean }>;
  }

  summarize(
    conversationId: string,
    range: { fromMessageId?: number; uptoMessageId?: number; note?: string },
  ) {
    return unwrap(
      client.post({
        security: BEARER,
        url: '/api/assistant/conversations/{conversation_id}/summarize',
        path: { conversation_id: conversationId },
        body: range,
        headers: JSON_HEADERS,
      }),
    );
  }

  async mentions(q: string, limit = 8): Promise<{ items: MentionItem[]; skipped: string[] }> {
    const page = await unwrap(searchAssistantMentions({ query: { q, limit } }));
    return {
      items: (page.items ?? []).map((m) => ({ kind: m.kind, id: m.id, label: m.label })),
      skipped: page.skipped ?? [],
    };
  }
}
