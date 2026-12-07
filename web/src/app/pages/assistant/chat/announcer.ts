import { ChangeDetectionStrategy, Component, inject } from '@angular/core';

import type { AssistantStreamEvent } from '../../../api/assistant-events';
import { ANNOUNCER } from '../contracts';
import type { ChatState } from './chat-state';
import { COPY } from './copy';

/**
 * What the one status region says for an event, or null (CHAT-A11Y-5). Only
 * state changes are announced, once each: never streamed text, never timers
 * (CHAT-A11Y-15).
 */
export function announcementFor(
  e: AssistantStreamEvent,
  before: ChatState,
  after: ChatState,
): string | null {
  switch (e.type) {
    case 'RUN_STARTED':
      return COPY['C-A11Y-1'];
    case 'RUN_FINISHED': {
      if (e.outcome === 'interrupt') {
        const reason = e.interrupts?.[0]?.reason;
        return reason === 'question' ? COPY['C-A11Y-11'] : COPY['C-A11Y-10'];
      }
      return e.result.ending === 'stopped' ? COPY['C-A11Y-7'] : COPY['C-A11Y-3'];
    }
    case 'RUN_ERROR':
      return COPY['C-A11Y-8'](e.message);
    case 'CUSTOM':
      if (e.name === 'stonks.tool_meta') {
        const prev = before.tools[e.value.toolCallId]?.meta?.status;
        const failed = e.value.status === 'failed' || e.value.status === 'timed_out';
        return failed && prev !== e.value.status ? COPY['C-A11Y-2'](e.value.label) : null;
      }
      return null;
    default:
      void after;
      return null;
  }
}

/**
 * The page's one visually hidden role="status" region (CHAT-A11Y-1). SHELL
 * places it once; every announcement goes through ANNOUNCER.
 */
@Component({
  // eslint-disable-next-line @angular-eslint/component-selector -- name fixed by contracts.ts
  selector: 'stk-announcer',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<div class="visually-hidden" role="status" aria-live="polite" aria-atomic="true">
    {{ announcer.message() }}
  </div>`,
})
export class Announcer {
  protected readonly announcer = inject(ANNOUNCER);
}
