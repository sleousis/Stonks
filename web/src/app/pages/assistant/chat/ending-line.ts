import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';

import type { Ending, ErrorCode, Outcome } from '../../../api/assistant-events';
import { COPY } from './copy';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';

export type EndingAction = 'retry' | 'continue' | 'keep_going' | 'undo' | null;

export interface EndingView {
  text: string;
  /** Admin-only fix line (C-ERR-1, C-ERR-11). */
  fix: string | null;
  action: EndingAction;
  actionLabel: string | null;
  /** A real failure: loss-toned callout. Otherwise one muted line. */
  failure: boolean;
  /** The server said when to try again: the answer counts down and retries once (C-LIVE-5, C-ERR-6). */
  retryAfterMs?: number;
  /** The countdown's words; the offline line (C-LIVE-5) when not set. */
  countdownText?: (n: number) => string;
}

function retryAfter(ms: number | undefined): number {
  return Math.max(1, Math.round((ms ?? 5000) / 1000));
}

/** The one line that closes an answer that did not simply finish (spec 9.3, C-END-*, C-ERR-*). */
export function endingView(
  ending: Ending | null,
  error: { code: ErrorCode; message: string; retryAfterMs?: number } | null,
  outcome: Outcome | null,
  maxSteps: number,
  isAdmin: boolean,
): EndingView | null {
  if (error) {
    const fail = (
      text: string,
      action: EndingAction = 'retry',
      fix: string | null = null,
    ): EndingView => ({
      text,
      fix,
      action,
      actionLabel: action === 'retry' ? t('Retry') : null,
      failure: true,
    });
    switch (error.code) {
      case 'model_offline':
        return {
          ...fail(COPY['C-ERR-1'], 'retry', isAdmin ? COPY['C-ERR-1-admin'] : null),
          ...(error.retryAfterMs ? { retryAfterMs: error.retryAfterMs } : {}),
        };
      case 'model_connect_timeout':
        return fail(COPY['C-ERR-2']);
      case 'model_first_byte_timeout':
        return fail(COPY['C-ERR-3']);
      case 'model_idle_timeout':
        return fail(COPY['C-ERR-4']);
      case 'turn_deadline':
        return fail(COPY['C-ERR-5']);
      case 'gpu_busy':
        // Another program holds the GPU (CHAT-FAIL-22): with a retry time the
        // answer counts down and tries once; without one, Retry waits for you.
        return {
          ...fail(COPY['C-ERR-6-plain']),
          ...(error.retryAfterMs
            ? { retryAfterMs: error.retryAfterMs, countdownText: COPY['C-ERR-6'] }
            : {}),
        };
      case 'model_overloaded':
        return fail(COPY['C-ERR-13'](retryAfter(error.retryAfterMs)), null);
      case 'model_not_found':
        return fail(COPY['C-ERR-11'], null, isAdmin ? error.message : t('Ask your admin.'));
      case 'model_oom':
        return fail(COPY['C-ERR-12']);
      case 'invalid_history':
        return fail(COPY['C-ERR-14']);
      case 'session_revoked':
        return fail(COPY['C-ERR-10'], null);
      case 'context_overflow':
        return fail(COPY['C-MEM-3'], null);
      default:
        return fail(error.message || t('The answer failed.'));
    }
  }
  const muted = (text: string, action: EndingAction, label: string | null): EndingView => ({
    text,
    fix: null,
    action,
    actionLabel: label,
    failure: false,
  });
  switch (ending) {
    case 'stopped': {
      const changes = outcome?.changes ?? [];
      return changes.length
        ? muted(
            COPY['C-END-6-changes'](changes.length, changes.map((c) => c.summary).join(', ')),
            'retry',
            t('Retry'),
          )
        : muted(COPY['C-LIVE-4'], 'retry', t('Retry'));
    }
    case 'length':
      return muted(COPY['C-END-1'], 'continue', t('Continue'));
    case 'empty_reasoning':
      return muted(COPY['C-END-2'], 'retry', t('Retry'));
    case 'max_steps':
      return muted(COPY['C-END-3'](maxSteps), 'keep_going', t('Keep going'));
    case 'loop_detected':
      return muted(COPY['C-END-4'], null, null);
    case 'repetition_stopped':
      return muted(COPY['C-END-5'], 'retry', t('Retry'));
    case 'deadline':
      return { ...muted(COPY['C-ERR-5'], 'retry', t('Retry')), failure: true };
    case 'interrupted':
      return { ...muted(COPY['C-ERR-8'], 'retry', t('Retry')), failure: true };
    case 'paused_update':
      return muted(COPY['C-END-7'], null, null);
    case 'awaiting_confirm':
      return muted(COPY['C-CONF-5'], null, null);
    case 'awaiting_input':
      return muted(COPY['C-STAT-8'], null, null);
    default:
      return null;
  }
}

/**
 * The ending line of an answer (CHAT-QUEUE-4): a stopped answer keeps its
 * text, reads "Stopped" and offers Retry. Real failures use a loss-toned
 * callout with a hairline all the way round.
 */
@Component({
  imports: [TranslatePipe],
  selector: 'app-ending-line',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (view(); as v) {
      <div
        class="ending"
        [class.failure]="v.failure"
        [attr.role]="v.failure ? 'group' : null"
        [attr.aria-label]="v.failure ? ('Answer failed' | t) : null"
      >
        <p class="text">
          @if (countdown() !== null) {
            {{ retryText() }}
          } @else {
            {{ v.text }}
          }
        </p>
        @if (v.fix) {
          <p class="fix">{{ v.fix }}</p>
        }
        @if (v.action) {
          <button type="button" class="act" data-ending-action (click)="act.emit(v.action)">
            {{ v.actionLabel }}
          </button>
        }
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .ending {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-3);
      margin-top: var(--space-2);
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .ending.failure {
      padding: var(--space-3) var(--space-4);
      border: 1px solid color-mix(in srgb, var(--down) 45%, transparent);
      border-radius: var(--r-sheet);
      background: var(--down-soft);
      color: var(--ink);
    }
    .text,
    .fix {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .fix {
      flex-basis: 100%;
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .act {
      min-height: 32px;
      padding: 0 var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      cursor: pointer;
    }
    .act:hover {
      border-color: var(--rule-control);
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
export class EndingLine {
  readonly ending = input<Ending | null>(null);
  readonly error = input<{ code: ErrorCode; message: string; retryAfterMs?: number } | null>(null);
  readonly outcome = input<Outcome | null>(null);
  readonly maxSteps = input(8);
  readonly isAdmin = input(false);
  /** This answer failed in front of you: an offline model is retried by itself (C-LIVE-5). */
  readonly autoRetry = input(false);
  readonly act = output<Exclude<EndingAction, null>>();

  protected readonly view = computed(() =>
    endingView(this.ending(), this.error(), this.outcome(), this.maxSteps(), this.isAdmin()),
  );
  /** Seconds left before the retry, or null when none is counting. */
  protected readonly countdown = signal<number | null>(null);
  protected readonly retryText = computed(() =>
    (this.view()?.countdownText ?? COPY['C-LIVE-5'])(this.countdown() ?? 0),
  );
  private timer: ReturnType<typeof setInterval> | null = null;

  constructor() {
    effect(() => {
      const ms = this.autoRetry() ? this.view()?.retryAfterMs : undefined;
      untracked(() => (ms ? this.startCountdown(ms) : this.cancel()));
    });
    inject(DestroyRef).onDestroy(() => this.cancel());
  }

  private startCountdown(ms: number): void {
    if (this.timer) return;
    const until = Date.now() + ms;
    const left = () => Math.max(0, Math.ceil((until - Date.now()) / 1000));
    this.countdown.set(left());
    this.timer = setInterval(() => {
      const n = left();
      this.countdown.set(n);
      if (n <= 0) {
        this.cancel();
        this.act.emit('retry');
      }
    }, 1000);
    document.addEventListener('keydown', this.onEscape, true);
  }

  /** Esc cancels a counting retry; Retry stays (C-LIVE-5). */
  private readonly onEscape = (e: KeyboardEvent): void => {
    if (e.key === 'Escape' && this.timer) this.cancel();
  };

  private cancel(): void {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    if (this.countdown() !== null) this.countdown.set(null);
    if (typeof document !== 'undefined')
      document.removeEventListener('keydown', this.onEscape, true);
  }
}
