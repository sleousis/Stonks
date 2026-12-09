import { signal } from '@angular/core';

import type { ChatMessage, ChatState } from './chat-state';
import { COPY } from './copy';
import { formatDuration } from './live-clock';

/** The recap shows only in chats with at least this many turns (spec 4.8). */
export const RECAP_MIN_TURNS = 3;

/**
 * One muted line above the composer when you come back to a chat whose
 * answer finished while the tab was hidden (spec 4.8, C-LIVE-6). The next
 * send or Esc dismisses it.
 */
export class AwayRecap {
  /** The line to show, or null. */
  readonly line = signal<string | null>(null);
  private wasRunning = false;
  private pending: string | null = null;
  private users = -1;
  private readonly onVisible = () => {
    if (this.doc?.visibilityState === 'visible' && this.pending) {
      this.line.set(this.pending);
      this.pending = null;
    }
  };

  constructor(
    private readonly doc: Document | null = typeof document === 'undefined' ? null : document,
  ) {
    this.doc?.addEventListener('visibilitychange', this.onVisible);
  }

  /** Called on every state change. */
  update(s: ChatState, running: boolean): void {
    const ended = this.wasRunning && !running;
    this.wasRunning = running;
    if (running) this.pending = null;
    if (!ended || this.doc?.visibilityState !== 'hidden') return;
    const turns = s.messages.filter((m) => m.role === 'user').length;
    if (turns < RECAP_MIN_TURNS) return;
    const answer = [...s.messages].reverse().find((m) => m.role === 'assistant');
    this.pending = recapOf(answer);
  }

  /** A new message of yours dismisses the line. */
  dismissOnSend(messages: readonly ChatMessage[]): void {
    const users = messages.filter((m) => m.role === 'user').length;
    if (this.users >= 0 && users > this.users) this.dismiss();
    this.users = users;
  }

  dismiss(): void {
    if (this.line()) this.line.set(null);
    this.pending = null;
  }

  dispose(): void {
    this.doc?.removeEventListener('visibilitychange', this.onVisible);
  }
}

export function recapOf(answer: ChatMessage | undefined): string | null {
  const s = answer?.summary;
  if (!answer || !s) return null;
  const changes = answer.outcome?.changes.length ?? s.changes;
  return COPY['C-LIVE-6'](formatDuration(s.elapsedMs), s.steps ?? 1, changes);
}
