import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';

import { BrandMark } from '../../../shared/ui/brand-mark';
import { STATUS_PORT } from '../contracts';
import { type Connection, ChatSession, FRESH_DELTA_MS } from './chat-session';
import type { LiveStatus } from './chat-state';
import { COPY } from './copy';
import { LiveClock, formatDuration, tokensText } from './live-clock';
import type { LiveUsage } from './live-events';
import { t } from '../../../core/i18n/translate';

/** No first word after this long reads as C-STAT-6 (CHAT-FAIL-3, F7). */
export const SLOW_FIRST_TOKEN_MS = 10_000;
/** Text stalls longer than this read as C-STAT-9 (R2.6). */
export const IDLE_NOTE_MS = 10_000;

export interface StatusInput {
  status: LiveStatus | null;
  running: boolean;
  /** A message is on its way (sent, no run yet). */
  sending: boolean;
  /** The running answer has a thinking, tool or text part. */
  hasWork: boolean;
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
  /** The model's usual load time in seconds, or null while unknown (CHAT-STREAM-6). */
  modelLoadEstimateS?: number | null;
  /** No frame for 20 s: the session checks the server (C-LIVE-3). */
  quiet?: boolean;
  usage?: LiveUsage | null;
}

/** How the mark moves: with fresh deltas, slowly while waiting, still and muted when stalled. */
export type StatusTone = 'active' | 'waiting' | 'stalled';

export interface StatusLineView {
  text: string;
  /** The live phase name. */
  phase: string;
  /** Elapsed counts from RUN_STARTED (spec 4.3); null while sending. */
  elapsedFrom: number | null;
  tokens: string | null;
  tone: StatusTone;
}

/**
 * The status line's words (spec 2 and 4.3, CHAT-STREAM-4: never empty from
 * send to the final event). The server owns the phase; the client only adds
 * "quiet". Elapsed time and tokens are drawn apart from the words, so the
 * phase reads the same every second.
 */
export function statusLine(i: StatusInput): StatusLineView | null {
  if (!i.running && !i.sending) return null;
  const from = i.runStartedAt;
  const tokens = i.usage ? tokensText(i.usage.completionTokens, i.usage.estimated) : null;
  const view = (text: string, phase: string, tone: StatusTone = 'active'): StatusLineView => ({
    text: i.quiet && phase !== 'reconnecting' ? `${text} · ${COPY['C-LIVE-3']}` : text,
    phase,
    elapsedFrom: from,
    tokens,
    tone: i.quiet ? 'stalled' : tone,
  });
  if (i.connection === 'reconnecting') return view(COPY['C-STAT-7'], 'reconnecting', 'stalled');
  if (!i.running)
    return {
      text: COPY['C-STAT-sending'],
      phase: 'sending',
      elapsedFrom: null,
      tokens: null,
      tone: 'waiting',
    };
  const s = i.status;
  if (s?.phase === 'finishing_write') return view(COPY['C-STAT-15'], 'finishing_write', 'waiting');
  if (i.stopping || s?.phase === 'stopping') return view(COPY['C-STAT-14'], 'stopping', 'waiting');
  if (i.stopError) return view(i.stopError, 'stop_failed', 'stalled');
  const slow = !i.hasWork && from !== null && i.now - from > SLOW_FIRST_TOKEN_MS;
  const step = (label: string) =>
    s?.step ? COPY['C-STAT-4'](s.step, s.maxSteps ?? i.maxSteps, label) : label;
  // A load seen by the status check (or one without switch details): the
  // usual time when known, "slower than usual" once past it (CHAT-STREAM-6).
  const estimate = i.modelLoadEstimateS ?? null;
  const loading = (since: number | null) =>
    COPY['C-STAT-loading'](
      estimate,
      estimate !== null && since !== null && i.now - since > estimate * 1000,
    );
  switch (s?.phase) {
    case 'queued':
      if (s.ahead) return view(COPY['C-STAT-1'](s.ahead), 'queued', 'waiting');
      if (i.modelLoadingSince != null)
        return view(loading(i.modelLoadingSince), 'loading_model', 'waiting');
      return view(COPY['C-STAT-13'], 'queued', 'waiting');
    case 'loading_model': {
      // A load is progress, never "still waiting": a cold 7 GB model on a busy
      // disk takes minutes (incident 2026-12-08, CHAT-STREAM-16).
      const sw = s.switch;
      if (sw?.status === 'warming')
        return view(COPY['C-STAT-warming'], 'loading_model:warming', 'waiting');
      const name = s.model ?? sw?.to_label;
      if (name && !sw?.slow) return view(COPY['C-STAT-2-model'](name), 'loading_model', 'waiting');
      if (!sw) return view(loading(i.modelLoadingSince ?? s.startedAt), 'loading_model', 'waiting');
      return view(
        COPY['C-STAT-loading'](sw.estimate_seconds ?? null, !!sw.slow),
        sw?.slow ? 'loading_model:slow' : 'loading_model',
        'waiting',
      );
    }
    case 'thinking':
      return view(step(COPY['C-STAT-3']), 'thinking');
    case 'tool':
      return view(step(s.label ?? s.toolLabel ?? t('Running a tool')), `tool:${s.step ?? 1}`);
    case 'checking_figures':
      return view(COPY['C-GRND-1'], 'checking');
    case 'idle_wait':
      return view(
        COPY['C-STAT-9'](Math.round((s.sinceMs ?? IDLE_NOTE_MS) / 1000)),
        'idle_wait',
        'stalled',
      );
    case 'writing':
      if (slow) return view(COPY['C-STAT-6'], 'slow', 'waiting');
      return view(step(COPY['C-STAT-5']), 'writing');
    case undefined:
      if (i.modelLoadingSince != null)
        return view(loading(i.modelLoadingSince), 'loading_model', 'waiting');
      return view(COPY['C-STAT-start'], 'waiting', 'waiting');
    default:
      // A phase this console does not know yet reads as the generic one (spec 3.2).
      return view(step(COPY['C-STAT-3']), 'thinking');
  }
}

/** Kept for older callers: the one time format of spec 4.9. */
export function elapsed(ms: number): string {
  return formatDuration(ms);
}

/**
 * The live line at the tail of the running answer (spec 4.2, 4.3): the
 * mark, what really runs, elapsed time, tokens and the Esc hint. It sits in
 * the role="log" region with aria-live off; phases are said by the session's
 * announcer, never by this line. It reads the one ticker; nothing above it does.
 */
@Component({
  selector: 'app-status-line',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BrandMark],
  template: `
    @if (view(); as v) {
      <div class="line" [attr.data-tone]="tone()" [attr.data-phase]="v.phase">
        <span class="mark" aria-hidden="true"><app-brand-mark mode="still" [size]="16" /></span>
        <span class="text">{{ v.text }}</span>
        @if (v.elapsedFrom !== null) {
          <span class="fig" aria-hidden="true">{{ timer() }}</span>
        }
        @if (v.tokens) {
          <span class="fig" aria-hidden="true">{{ v.tokens }}</span>
        }
        <span class="hint" aria-hidden="true">{{ hint }}</span>
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .line {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      column-gap: var(--space-2);
      row-gap: 2px;
      min-height: 28px;
      margin: var(--space-2) 0 0;
      color: var(--ink);
      font-size: var(--text-sm);
    }
    .line > * + *:not(.text)::before {
      content: '·';
      margin-right: var(--space-2);
      color: var(--muted);
    }
    .mark {
      display: inline-flex;
      color: var(--mark);
      transition: color var(--dur-fast) var(--ease-out);
    }
    .mark app-brand-mark {
      color: inherit;
    }
    [data-tone='active'] .mark {
      animation: pulse 1.2s ease-in-out infinite;
    }
    [data-tone='waiting'] .mark {
      animation: pulse 2.4s ease-in-out infinite;
    }
    [data-tone='stalled'] .mark {
      color: var(--muted);
    }
    [data-tone='stalled'] .text {
      color: var(--ink-2);
    }
    @keyframes pulse {
      0%,
      100% {
        opacity: 1;
      }
      50% {
        opacity: 0.45;
      }
    }
    .text {
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .fig {
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-xs);
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }
    .hint {
      color: var(--muted);
      font-size: var(--text-xs);
      white-space: nowrap;
    }
    @media (pointer: coarse) {
      .hint {
        display: none;
      }
    }
    @media (prefers-reduced-motion: reduce) {
      [data-tone] .mark {
        animation: none;
      }
    }
  `,
})
export class StatusLine {
  private readonly session = inject(ChatSession);
  private readonly status = inject(STATUS_PORT);
  private readonly clock = inject(LiveClock);
  protected readonly hint = COPY['C-LIVE-1'];

  /** Everything but the clock: the words change only when the phase does. */
  private readonly base = computed(() => {
    const s = this.session.state();
    const answer = s.run ? s.messages.find((m) => m.key === s.run!.answerKey) : null;
    return {
      status: s.status,
      running: s.run !== null,
      sending: s.messages.some((m) => m.local === 'sending'),
      hasWork: !!answer?.parts.some((p) => p.kind !== 'text' || p.text.length > 0),
      connection: this.session.connection(),
      maxSteps: this.status.maxSteps(),
      runStartedAt: s.run?.startedAt ?? null,
      stopping: this.session.stopping(),
      stopError: this.session.stopError(),
      modelLoadingSince: this.status.modelLoadingSince?.() ?? null,
      modelLoadEstimateS: this.status.modelLoadEstimateS?.() ?? null,
      quiet: this.session.quiet(),
      usage: s.usage,
    };
  });

  protected readonly view = computed(() =>
    statusLine({ ...this.base(), now: this.clock.second() }),
  );

  /** Pulse with real deltas only; a quiet stream never looks like work (spec 4.3). */
  protected readonly tone = computed(() => {
    const v = this.view();
    if (!v || v.tone !== 'active') return v?.tone ?? 'waiting';
    this.clock.second(); // re-read each second: freshness fades without a new event
    const fresh = Date.now() - this.session.lastDeltaAt() < FRESH_DELTA_MS;
    return fresh || v.phase.startsWith('tool') ? 'active' : 'waiting';
  });

  protected readonly timer = computed(() => {
    const v = this.view();
    return v && v.elapsedFrom !== null ? formatDuration(this.clock.second() - v.elapsedFrom) : '';
  });
}
