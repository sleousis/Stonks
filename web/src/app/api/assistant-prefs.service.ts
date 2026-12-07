import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import type { Prefs } from '../pages/assistant/shell/models';
import { unwrap } from './api-call';
import {
  exportAllAssistantData,
  getAssistantPrefs,
  updateAssistantPrefs,
} from './generated/sdk.gen';
import type { PrefsUpdate, PrefsView } from './generated/types.gen';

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

  /** Chats, skills and attachments as one zip (CHAT-PRIV-8). */
  async exportAll(): Promise<Blob> {
    const data = await unwrap(exportAllAssistantData({ ...AS_BLOB }));
    return data instanceof Blob ? data : new Blob([String(data ?? '')]);
  }
}
