import { ChangeDetectionStrategy, Component, inject } from '@angular/core';

import type { AssistantStreamEvent } from '../../../api/assistant-events';
import { ANNOUNCER } from '../contracts';
import type { ChatState, ThinkingPart } from './chat-state';
import { COPY } from './copy';
import { jobReportLine } from './job-report';
import { formatDuration } from './live-clock';
import { outcomeText } from './outcome-line';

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
      if (e.result.ending === 'paused_update') return COPY['C-END-7'];
      return e.result.ending === 'stopped' ? COPY['C-A11Y-7'] : COPY['C-A11Y-3'];
    }
    case 'RUN_ERROR':
      return COPY['C-A11Y-8'](e.message);
    case 'REASONING_START':
    case 'REASONING_MESSAGE_START':
    case 'REASONING_MESSAGE_CONTENT':
    case 'REASONING_MESSAGE_END':
    case 'REASONING_END':
    case 'TEXT_MESSAGE_START':
    case 'TEXT_MESSAGE_CONTENT':
    case 'TOOL_CALL_START':
      return thinkingChange(before, after);
    case 'CUSTOM':
      if (e.name === 'stonks.tool_meta') {
        const prev = before.tools[e.value.toolCallId]?.meta?.status;
        const failed = e.value.status === 'failed' || e.value.status === 'timed_out';
        if (failed && prev !== e.value.status) return COPY['C-A11Y-2'](e.value.label);
        // A tool starting is said once, by its label (spec 4.10).
        if (e.value.status === 'running' && prev === undefined) return e.value.label || null;
        return null;
      }
      if ((e.name as string) === 'stonks.plan') return planChange(before, after);
      if ((e.name as string) === 'stonks.stop_ack') return COPY['C-STAT-14'];
      // A job of this chat ended (CHAT-FAIL-37).
      if (e.name === 'stonks.notice')
        return e.value.kind === 'job_finished' ? jobReportLine(e.value) : null;
      // A draft, an alert or a run started: its confirmation line (CHAT-STATE-7).
      if (e.name === 'stonks.outcome') {
        const o = e.value;
        return o.changes.length || o.suggestedOrders > 0 ? outcomeText(o) : null;
      }
      return null;
    default:
      return null;
  }
}

function thinkingParts(s: ChatState): ThinkingPart[] {
  const key = s.run?.answerKey;
  const answer = key ? s.messages.find((m) => m.key === key) : null;
  return (answer?.parts.filter((p) => p.kind === 'thinking') ?? []) as ThinkingPart[];
}

/** "Thinking" for the run's first segment, "Thought for {d}" as each ends. Never the stream. */
function thinkingChange(before: ChatState, after: ChatState): string | null {
  const was = thinkingParts(before);
  const now = thinkingParts(after);
  for (let i = 0; i < now.length; i++) {
    const p = now[i];
    const old = was[i];
    if (old && old.endedAt === null && p.endedAt !== null && !p.stopped) {
      return COPY['C-THINK-2'](formatDuration(p.durationMs ?? p.endedAt - p.startedAt));
    }
  }
  if (was.length === 0 && now.length > 0) return COPY['C-A11Y-thinking'];
  return null;
}

/** "Plan step {n} of {total}: {text}" when the active step changes. */
function planChange(before: ChatState, after: ChatState): string | null {
  const items = after.plan?.items ?? [];
  const i = items.findIndex((x) => x.status === 'active');
  if (i < 0) return null;
  const prev = before.plan?.items.find((x) => x.status === 'active');
  if (prev && prev.id === items[i].id && before.plan?.runId === after.plan?.runId) return null;
  return COPY['C-A11Y-plan'](i + 1, items.length, items[i].text);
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
