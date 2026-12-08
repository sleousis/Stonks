import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  untracked,
} from '@angular/core';

import type { StatusValue } from '../../../api/assistant-events';
import { BrandMark } from '../../../shared/ui/brand-mark';
import { ANNOUNCER } from '../contracts';
import type { Connection } from './chat-session';
import { COPY } from './copy';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';

/** No first word after this long reads as C-STAT-6 with Cancel (CHAT-FAIL-3). */
export const SLOW_FIRST_TOKEN_MS = 10_000;
/** Text stalls longer than this read as C-STAT-9 with Stop (R2.6). */
export const IDLE_NOTE_MS = 10_000;

export interface StatusInput {
  status: StatusValue | null;
  running: boolean;
  /** A message is on its way (sent, no run yet). */
  sending: boolean;
  /** The running answer has shown text. */
  hasText: boolean;
  connection: Connection;
  maxSteps: number;
  runStartedAt: number | null;
  now: number;
  /** Stop was pressed and the turn has not ended yet (CHAT-QUEUE-4). */
  stopping?: boolean;
  /** The last stop failed (CHAT-CONV-3). */
  stopError?: string | null;
  /** A model load runs on the server since then (the status check), or null. */
  modelLoadingSince?: number | null;
}

export interface StatusLineView {
  text: string;
  /** The live phase name, announced once when it starts (CHAT-A11Y-15). */
  phase: string;
  elapsedFrom: number | null;
  action: 'cancel' | 'stop' | null;
}

/**
 * The status line's words (CHAT-STREAM-4: never empty from send to the final
 * event). Elapsed time is drawn apart from the words so no live region reads
 * the ticking timer (CHAT-A11Y-15).
 */
export function statusLine(i: StatusInput): StatusLineView | null {
  if (!i.running && !i.sending) return null;
  if (i.connection === 'reconnecting')
    return { text: COPY['C-STAT-7'], phase: 'reconnecting', elapsedFrom: null, action: 'stop' };
  if (!i.running)
    return { text: COPY['C-STAT-sending'], phase: 'sending', elapsedFrom: null, action: null };
  if (i.stopping)
    return {
      text: COPY['C-STOP-stopping-short'],
      phase: 'stopping',
      elapsedFrom: null,
      action: null,
    };
  if (i.stopError)
    return { text: i.stopError, phase: 'stop_failed', elapsedFrom: null, action: 'stop' };
  const s = i.status;
  const from = s?.startedAt ?? i.runStartedAt;
  const slow =
    !i.hasText && i.runStartedAt !== null && i.now - i.runStartedAt > SLOW_FIRST_TOKEN_MS;
  switch (s?.phase) {
    case 'queued':
      if (!s.ahead && i.modelLoadingSince != null)
        return {
          text: COPY['C-STAT-loading'](null, false),
          phase: 'loading_model',
          elapsedFrom: Math.min(i.modelLoadingSince, from ?? i.modelLoadingSince),
          action: 'stop',
        };
      return {
        text: COPY['C-STAT-1'](s.ahead ?? 0),
        phase: 'queued',
        elapsedFrom: from,
        action: 'cancel',
      };
    case 'loading_model': {
      // A load is progress, never "still waiting": a cold 7 GB model on a busy
      // disk takes minutes (incident 2026-12-08). The timer counts from the start.
      const sw = s.switch;
      if (sw?.status === 'warming')
        return {
          text: COPY['C-STAT-warming'],
          phase: 'loading_model:warming',
          elapsedFrom: from,
          action: 'stop',
        };
      return {
        text: COPY['C-STAT-loading'](sw?.estimate_seconds ?? null, !!sw?.slow),
        phase: sw?.slow ? 'loading_model:slow' : 'loading_model',
        elapsedFrom: from,
        action: 'stop',
      };
    }
    case 'thinking':
      return { text: COPY['C-STAT-3'], phase: 'thinking', elapsedFrom: from, action: 'stop' };
    case 'tool':
      return {
        text: COPY['C-STAT-4'](s.step ?? 1, s.maxSteps ?? i.maxSteps, s.toolLabel ?? t('tool')),
        phase: `tool:${s.step ?? 1}`,
        elapsedFrom: from,
        action: 'stop',
      };
    case 'checking_figures':
      return { text: COPY['C-GRND-1'], phase: 'checking', elapsedFrom: null, action: null };
    case 'idle_wait':
      return {
        text: COPY['C-STAT-9'](Math.round((s.sinceMs ?? IDLE_NOTE_MS) / 1000)),
        phase: 'idle_wait',
        elapsedFrom: null,
        action: 'stop',
      };
    case 'writing':
      return { text: COPY['C-STAT-5'], phase: 'writing', elapsedFrom: null, action: 'stop' };
    default:
      if (!s && i.modelLoadingSince != null)
        return {
          text: COPY['C-STAT-loading'](null, false),
          phase: 'loading_model',
          elapsedFrom: i.modelLoadingSince,
          action: 'stop',
        };
      return slow
        ? { text: COPY['C-STAT-6'], phase: 'slow', elapsedFrom: from, action: 'cancel' }
        : { text: COPY['C-STAT-start'], phase: 'waiting', elapsedFrom: from, action: 'stop' };
  }
}

export function elapsed(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/**
 * One line under the transcript while a turn runs: the brand mark loading,
 * static words, a mono timer and Stop or Cancel (spec 9.5, R3 F9).
 */
@Component({
  selector: 'app-status-line',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, BrandMark],
  template: `
    @if (view(); as v) {
      <div class="line">
        <app-brand-mark mode="loading" [size]="18" aria-hidden="true" />
        <span class="text">{{ v.text }}</span>
        @if (v.elapsedFrom !== null) {
          <span class="timer" aria-hidden="true">{{ timer() }}</span>
        }
        @if (v.action) {
          <button
            type="button"
            class="act"
            [attr.aria-label]="
              v.action === 'stop' ? ('Stop the answer' | t) : ('Cancel the answer' | t)
            "
            (click)="stop.emit()"
          >
            {{ v.action === 'stop' ? ('Stop' | t) : ('Cancel' | t) }}
          </button>
        }
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
      min-height: 36px;
    }
    .line {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      min-height: 36px;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .text {
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .timer {
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-xs);
      font-variant-numeric: tabular-nums;
    }
    .act {
      min-height: 32px;
      margin-left: auto;
      padding: 0 var(--space-3);
      border: 0;
      border-radius: var(--r-ctl);
      background: transparent;
      color: var(--ink-2);
      font: inherit;
      cursor: pointer;
    }
    .act:hover {
      background: var(--hover);
      color: var(--ink);
    }
    .act:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .act {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class StatusLine {
  /** The status input; `now` is the view's ticking server clock. */
  readonly state = input.required<StatusInput>();
  readonly stop = output<void>();

  private readonly announcer = inject(ANNOUNCER);
  protected readonly view = computed(() => statusLine(this.state()));
  private readonly phase = computed(() => this.view()?.phase ?? null);

  constructor() {
    // Each phase is said once when it starts; the timer never is (CHAT-A11Y-15).
    // Stopping and a failed stop are said by the session.
    effect(() => {
      const p = this.phase();
      untracked(() => {
        const v = this.view();
        if (!p || !v || p === 'sending' || p === 'stopping' || p === 'stop_failed') return;
        this.announcer.announce(v.text);
      });
    });
  }
  protected readonly timer = computed(() => {
    const v = this.view();
    return v && v.elapsedFrom !== null ? elapsed(this.state().now - v.elapsedFrom) : '';
  });
}
