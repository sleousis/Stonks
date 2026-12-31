import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import type { Prefs } from '../pages/assistant/shell/models';
import { unwrap } from './api-call';
import {
  createAssistantMemory,
  deleteAssistantMemory,
  exportAllAssistantData,
  getAssistantPrefs,
  listAssistantMemories,
  updateAssistantMemory,
  updateAssistantPrefs,
} from './generated/sdk/assistant.gen';
import type { MemoryView, PrefsUpdate, PrefsView } from './generated/types.gen';

/** A note you asked the assistant to keep (CHAT-MEM-12). */
export interface Memory {
  id: string;
  text: string;
  updatedAt: string;
}

/** Longest memory the server keeps. */
export const MEMORY_MAX = 500;

function toMemory(v: MemoryView): Memory {
  return { id: v.id, text: v.text, updatedAt: v.updatedAt };
}

const AS_BLOB = { responseType: 'blob' } as object;

export function toPrefs(v: PrefsView): Prefs {
  return {
    customInstructions: v.instructions ?? '',
    customInstructionsVersion: v.instructionsVersion ?? 0,
    firstVisitDone: v.firstVisitDone ?? false,
    singleKeyShortcuts: v.singleKeyShortcuts ?? true,
    notifyOnReady: v.notifyOnReady ?? false,
    retentionDays: v.retentionDays ?? null,
  };
}

/**
 * Your assistant preferences: custom instructions (versioned, CHAT-MEM-11),
 * first visit done (CHAT-STATE-3), single-key shortcuts (CHAT-KEY-3),
 * notify when an answer is ready (CHAT-PHONE-10, off by default) and how
 * long chats are kept (CHAT-PRIV-7); and the export of all your data.
 */
@Injectable({ providedIn: 'root' })
export class AssistantPrefsService {
  async get(): Promise<Prefs> {
    return toPrefs(await unwrap(getAssistantPrefs({ headers: SILENT_HEADERS })));
  }

  async update(change: Partial<Prefs>, baseInstructionsVersion?: number): Promise<Prefs> {
    const body: PrefsUpdate = {};
    if (change.customInstructions !== undefined) {
      body.instructions = change.customInstructions;
      body.baseInstructionsVersion = baseInstructionsVersion ?? null;
    }
    if (change.firstVisitDone !== undefined) body.firstVisitDone = change.firstVisitDone;
    if (change.singleKeyShortcuts !== undefined)
      body.singleKeyShortcuts = change.singleKeyShortcuts;
    if (change.notifyOnReady !== undefined) body.notifyOnReady = change.notifyOnReady;
    if (change.retentionDays !== undefined) body.retentionDays = change.retentionDays;
    return toPrefs(await unwrap(updateAssistantPrefs({ body })));
  }

  /** Your saved memories, oldest first (CHAT-MEM-12). */
  async memories(): Promise<Memory[]> {
    return (await unwrap(listAssistantMemories({ headers: SILENT_HEADERS }))).map(toMemory);
  }

  /**
   * Save a memory because you asked (/remember or settings). With a chat id
   * the chat shows "Saved to memory".
   */
  async remember(text: string, conversationId: string | null = null): Promise<Memory> {
    return toMemory(
      await unwrap(
        createAssistantMemory({ body: { text, conversationId: conversationId ?? null } }),
      ),
    );
  }

  async editMemory(id: string, text: string): Promise<Memory> {
    return toMemory(
      await unwrap(updateAssistantMemory({ path: { memory_id: id }, body: { text } })),
    );
  }

  async forget(id: string): Promise<void> {
    await unwrap(deleteAssistantMemory({ path: { memory_id: id } }));
  }

  /** Chats, skills and attachments as one zip (CHAT-PRIV-8). */
  async exportAll(): Promise<Blob> {
    const data = await unwrap(exportAllAssistantData({ ...AS_BLOB }));
    return data instanceof Blob ? data : new Blob([String(data ?? '')]);
  }
}
