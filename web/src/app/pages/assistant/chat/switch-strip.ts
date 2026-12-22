import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';

import { t } from '../../../core/i18n/translate';
import {
  ANNOUNCER,
  MODEL_PORT,
  type ModelChoice,
  type ModelSwitch,
  OPEN_PHASES,
} from '../contracts';
import { MODEL_COPY, failureReason } from './model-copy';

/** "X is ready" stays this long before the strip closes (CHAT-MODEL-3). */
export const READY_SHOWN_MS = 3_000;
/** "Switch cancelled" stays this long. */
export const CANCELLED_SHOWN_MS = 3_000;

export type StripTone = 'progress' | 'done' | 'warn' | 'error';
export type StripAction = 'cancel' | 'retry_now' | 'try_again' | 'dismiss' | 'thinking_off';

export interface StripView {
  /** Where the switch is, for tests and data attributes. */
  state: string;
  tone: StripTone;
  /** The words. The elapsed seconds are never part of them (CHAT-MODEL-32). */
  text: string;
  /** Live seconds shown after the words, outside every live region. */
  elapsedS: number | null;
  /** Words after the seconds: the usual time, or the first-loads note. */
  after: string | null;
  /** A second line: Taking longer than usual, a going-back note, an admin fix. */
  note: string | null;
  actions: StripAction[];
  /** Said once when this state starts; null: nothing to say. */
  announce: string | null;
}

/**
 * What the switch strip says (CHAT-MODEL-3 to -7, -12 to -18, -22, -25, -28).
 * Pure: the store's switch, the clock and whether you are an admin. Null when
 * there is nothing to show.
 */
export function stripView(
  sw: ModelSwitch | null,
  now: number,
  loadedLabel: string | null,
): StripView | null {
  if (!sw) return null;
  const to = sw.toLabel;
  const open = OPEN_PHASES.includes(sw.status);
  const cancel: StripAction[] = sw.mine && open ? ['cancel'] : [];
  const startAnnounce = MODEL_COPY.announceStart(to);
  switch (sw.status) {
    case 'waiting':
      return {
        state: 'waiting',
        tone: 'progress',
        text:
          sw.waitingForOtherChat && loadedLabel
            ? MODEL_COPY.waitingOther(loadedLabel, Math.max(1, sw.queuePosition ?? 1), sw.waitS)
            : MODEL_COPY.waiting(to),
        elapsedS: null,
        after: null,
        note: sw.notice,
        actions: cancel,
        announce: startAnnounce,
      };
    case 'unloading':
      return {
        state: 'unloading',
        tone: 'progress',
        text: MODEL_COPY.unloading(sw.fromLabel ?? loadedLabel ?? t('the model')),
        elapsedS: null,
        after: null,
        note: sw.notice,
        actions: cancel,
        announce: startAnnounce,
      };
    case 'loading': {
      const from = sw.loadStartedAt ?? sw.phaseStartedAt ?? sw.createdAt;
      const elapsedS = Math.max(0, Math.floor((now - from) / 1000));
      const after =
        sw.estimateS !== null && !sw.firstLoads
          ? MODEL_COPY.usually(sw.estimateS)
          : MODEL_COPY.firstLoads;
      return {
        state: sw.slow ? 'loading_slow' : 'loading',
        tone: sw.slow ? 'warn' : 'progress',
        text: sw.reason === 'scheduled' ? MODEL_COPY.loadingScheduled(to) : MODEL_COPY.loading(to),
        elapsedS,
        after,
        note: sw.slow ? MODEL_COPY.slow : sw.notice,
        actions: cancel,
        announce: startAnnounce,
      };
    }
    case 'warming':
      return {
        state: 'warming',
        tone: 'progress',
        text: MODEL_COPY.warming(to),
        elapsedS: null,
        after: null,
        note: sw.notice,
        actions: cancel,
        announce: startAnnounce,
      };
    case 'ready': {
      const partial = sw.placement === 'partial' || sw.placement === 'cpu';
      const fresh = sw.finishedAt === null || now - sw.finishedAt < READY_SHOWN_MS;
      if (partial)
        return {
          state: 'ready_partial',
          tone: 'warn',
          text: MODEL_COPY.partial(to),
          elapsedS: null,
          after: null,
          note: sw.adminHint,
          actions: ['dismiss'],
          announce: MODEL_COPY.partial(to),
        };
      if (!fresh) return null;
      return {
        state: 'ready',
        tone: 'done',
        text: MODEL_COPY.ready(to),
        elapsedS: null,
        after: null,
        note: null,
        actions: [],
        announce: MODEL_COPY.ready(to),
      };
    }
    case 'cancelled': {
      if (!sw.mine || sw.errorCode === 'superseded') return null;
      const fresh = sw.finishedAt === null || now - sw.finishedAt < CANCELLED_SHOWN_MS;
      if (!fresh && !sw.notice) return null;
      return {
        state: 'cancelled',
        tone: 'done',
        text: MODEL_COPY.cancelled,
        elapsedS: null,
        after: null,
        note: sw.notice,
        actions: sw.notice ? ['dismiss'] : [],
        announce: MODEL_COPY.cancelled,
      };
    }
    case 'interrupted':
      if (!sw.mine) return null;
      return {
        state: 'interrupted',
        tone: 'error',
        text: MODEL_COPY.interrupted(to),
        elapsedS: null,
        after: null,
        note: null,
        actions: ['try_again', 'dismiss'],
        announce: MODEL_COPY.interrupted(to),
      };
    case 'failed': {
      if (!sw.mine && sw.reason !== 'fallback') return null;
      const why = failureReason(sw.errorCode, sw.error);
      if (sw.errorCode === 'unreachable' && sw.retryAt !== null) {
        const s = Math.max(0, Math.ceil((sw.retryAt - now) / 1000));
        return {
          state: 'unreachable',
          tone: 'error',
          text: MODEL_COPY.unreachable(s),
          elapsedS: null,
          after: null,
          note: sw.adminHint,
          actions: sw.mine ? ['retry_now', 'dismiss'] : ['dismiss'],
          announce: MODEL_COPY.announceFailed(why),
        };
      }
      // A model that is not installed, a pause or a lock cannot be fixed by trying again now.
      const final = ['not_installed', 'paused', 'load_failed_recently', 'locked'].includes(
        sw.errorCode ?? '',
      );
      return {
        state: `failed:${sw.errorCode ?? 'unknown'}`,
        tone: 'error',
        text: sw.error ?? MODEL_COPY.announceFailed(why),
        elapsedS: null,
        after: null,
        note: sw.adminHint ?? sw.notice,
        actions: final || !sw.mine ? ['dismiss'] : ['try_again', 'dismiss'],
        announce: MODEL_COPY.announceFailed(why),
      };
    }
  }
}

/** What the slow mode line reads (CHAT-FAIL-19). */
export interface SlowModeInput {
  loaded: string | null;
  placement: 'gpu' | 'partial' | 'cpu' | null;
  /** The model this chat answers on. */
  chatModel: string | null;
  models: readonly ModelChoice[];
  thinking: boolean;
  thinkingAllowed: boolean;
}

/**
 * The slow mode line (CHAT-FAIL-19): this chat's model is loaded partly or
 * wholly on the processor, so answers are slow and the server gives them
 * more time between words. Offers to turn Thinking off when it is on and
 * can be turned off. Null on the GPU, for another model or when unknown.
 */
export function slowModeView(i: SlowModeInput): StripView | null {
  if (i.placement !== 'partial' && i.placement !== 'cpu') return null;
  if (!i.chatModel || i.loaded !== i.chatModel) return null;
  const m = i.models.find((c) => c.id === i.chatModel);
  const label = m?.label ?? i.chatModel;
  const text =
    i.placement === 'cpu' ? MODEL_COPY.slowModeCpu(label) : MODEL_COPY.slowModePartial(label);
  const canTurnOff = i.thinking && i.thinkingAllowed && (m?.supportsThinking ?? true);
  return {
    state: 'slow_mode',
    tone: 'warn',
    text,
    elapsedS: null,
    after: null,
    note: MODEL_COPY.slowModeNote,
    actions: canTurnOff ? ['thinking_off', 'dismiss'] : ['dismiss'],
    announce: text,
  };
}

/**
 * One line above the composer while a model switch runs, and for its result
 * (CHAT-MODEL-3, -31, -32). Each phase is announced once when it starts; the
 * seconds tick outside every live region; focus never moves. The 44 px
 * Cancel switch stops the switch (CHAT-MODEL-7).
 */
@Component({
  selector: 'app-switch-strip',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (view(); as v) {
      <div
        class="strip"
        [attr.data-tone]="v.tone"
        [attr.data-state]="v.state"
        data-region="model-switch"
      >
        <span class="icon" aria-hidden="true">
          @if (v.tone === 'progress') {
            <svg class="spin" viewBox="0 0 16 16" width="16" height="16">
              <circle
                cx="8"
                cy="8"
                r="6"
                fill="none"
                stroke="currentColor"
                stroke-opacity="0.25"
                stroke-width="2"
              />
              <path
                d="M8 2a6 6 0 0 1 6 6"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
              />
            </svg>
          } @else if (v.tone === 'done') {
            <svg viewBox="0 0 16 16" width="16" height="16">
              <path
                d="M3.5 8.5 6.5 11.5 12.5 4.5"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
              />
            </svg>
          } @else {
            <svg viewBox="0 0 16 16" width="16" height="16">
              <circle cx="8" cy="8" r="6.25" fill="none" stroke="currentColor" stroke-width="1.5" />
              <path
                d="M8 4.5v4.25"
                stroke="currentColor"
                stroke-width="1.75"
                stroke-linecap="round"
              />
              <circle cx="8" cy="11.25" r="1" fill="currentColor" />
            </svg>
          }
        </span>
        <p class="words">
          <span class="text">{{ v.text }}</span>
          @if (v.elapsedS !== null) {
            <span class="secs num" aria-hidden="true">, {{ v.elapsedS }} s</span>
          }
          @if (v.after) {
            <span class="after"> {{ v.after }}</span>
          }
          @if (v.note) {
            <span class="note">{{ v.note }}</span>
          }
        </p>
        @if (v.actions.length) {
          <div class="acts">
            @for (a of v.actions; track a) {
              <button type="button" class="act" [class.quiet]="a === 'dismiss'" (click)="act(a)">
                {{ label(a) }}
              </button>
            }
          </div>
        }
      </div>
    } @else if (model.awayLine(); as away) {
      <div class="strip" data-tone="done" data-state="away" data-region="model-switch">
        <p class="words">
          <span class="text">{{ away }}</span>
        </p>
        <div class="acts">
          <button type="button" class="act quiet" (click)="model.dismissAway()">
            {{ dismissWord }}
          </button>
        </div>
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .strip {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-width: 0;
      margin-bottom: var(--space-2);
      padding: var(--space-1) var(--space-1) var(--space-1) var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--sunk);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .strip[data-tone='progress'] {
      border-color: var(--accent-line);
      background: var(--accent-soft);
      color: var(--ink);
    }
    .strip[data-tone='warn'] {
      border-color: var(--warn);
      background: var(--warn-soft);
      color: var(--ink);
    }
    .strip[data-tone='error'] {
      border-color: var(--down);
      background: var(--down-soft);
      color: var(--ink);
    }
    .icon {
      display: inline-grid;
      flex: none;
      place-items: center;
      color: var(--accent);
    }
    .strip[data-tone='warn'] .icon {
      color: var(--warn);
    }
    .strip[data-tone='error'] .icon {
      color: var(--down);
    }
    .strip[data-tone='done'] .icon {
      color: var(--up);
    }
    .spin {
      animation: spin 0.9s linear infinite;
    }
    @keyframes spin {
      to {
        transform: rotate(360deg);
      }
    }
    @media (prefers-reduced-motion: reduce) {
      .spin {
        animation: none;
      }
    }
    .words {
      flex: 1;
      min-width: 0;
      margin: 0;
      padding: var(--space-1) 0;
      line-height: 1.4;
      overflow-wrap: anywhere;
    }
    .num {
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
    }
    .after {
      color: var(--ink-2);
    }
    .note {
      display: block;
      color: var(--ink-2);
      font-size: var(--text-xs);
    }
    .acts {
      display: flex;
      flex: none;
      gap: var(--space-1);
    }
    .act {
      min-width: var(--touch-min);
      min-height: var(--touch-min);
      padding: 0 var(--space-3);
      border: 1px solid var(--rule-control);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      font-size: var(--text-sm);
      font-weight: var(--weight-label);
      cursor: pointer;
    }
    .act.quiet {
      border-color: transparent;
      background: transparent;
      color: var(--ink-2);
    }
    .act:hover {
      background: var(--hover);
    }
    .act:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (max-width: 599.98px) {
      .strip {
        flex-wrap: wrap;
      }
      .words {
        flex-basis: calc(100% - 2rem);
      }
      .acts {
        margin-left: auto;
      }
    }
  `,
})
export class SwitchStrip {
  /** The clock, from the chat view (one timer for the whole chat). */
  readonly now = input(0);
  /** The model this chat answers on, for the slow mode line (CHAT-FAIL-19). */
  readonly chatModel = input<string | null>(null);
  /** Thinking is on for this chat. */
  readonly thinking = input(false);
  /** Turn Thinking off was pressed on the slow mode line. */
  readonly thinkingOff = output<void>();
  protected readonly model = inject(MODEL_PORT);
  private readonly announcer = inject(ANNOUNCER);
  protected readonly dismissWord = MODEL_COPY.dismiss;

  /** The model and placement whose slow mode line was dismissed. */
  private readonly slowDismissed = signal<string | null>(null);
  private readonly slowKey = computed(() => `${this.model.loaded()}:${this.model.placement()}`);
  private readonly slow = computed(() => {
    if (this.slowDismissed() === this.slowKey()) return null;
    return slowModeView({
      loaded: this.model.loaded(),
      placement: this.model.placement(),
      chatModel: this.chatModel(),
      models: this.model.models(),
      thinking: this.thinking(),
      thinkingAllowed: this.model.thinkingAllowed(),
    });
  });
  /** A switch wins; with none, the slow mode line (CHAT-FAIL-19). */
  protected readonly view = computed(
    () =>
      stripView(this.model.current(), this.now(), this.model.loadedLabel()) ??
      (this.model.awayLine() ? null : this.slow()),
  );
  /** Said once per switch and state, never on a tick. */
  private readonly said = new Set<string>();
  /** The phase key alone, so the effect runs when the phase changes, not every second. */
  private readonly phaseKey = computed(() => {
    const sw = this.model.current();
    const v = this.view();
    if (v?.state === 'slow_mode' && v.announce)
      return { key: `slow:${this.slowKey()}`, text: v.announce };
    if (!sw || !v?.announce) return null;
    // The open phases share one announcement: "Switching to X" (CHAT-MODEL-32).
    const open = OPEN_PHASES.includes(sw.status);
    return { key: `${sw.id}:${open ? 'open' : v.state}`, text: v.announce };
  });

  constructor() {
    effect(() => {
      const k = this.phaseKey();
      if (!k) return;
      untracked(() => {
        if (this.said.has(k.key)) return;
        this.said.add(k.key);
        this.announcer.announce(k.text);
      });
    });
  }

  protected label(a: StripAction): string {
    switch (a) {
      case 'cancel':
        return MODEL_COPY.cancelSwitch;
      case 'retry_now':
        return MODEL_COPY.retryNow;
      case 'try_again':
        return MODEL_COPY.tryAgain;
      case 'thinking_off':
        return MODEL_COPY.thinkingOff;
      default:
        return MODEL_COPY.dismiss;
    }
  }

  protected act(a: StripAction): void {
    if (this.view()?.state === 'slow_mode') {
      if (a === 'thinking_off') this.thinkingOff.emit();
      else this.slowDismissed.set(this.slowKey());
      return;
    }
    const sw = this.model.current();
    if (!sw) return;
    switch (a) {
      case 'cancel':
        void this.model.cancel(sw.id);
        return;
      case 'retry_now':
      case 'try_again':
        void this.model.retry(sw.id);
        return;
      default:
        // the same news as the slow mode line: dismissing one dismisses both
        if (this.view()?.state === 'ready_partial') this.slowDismissed.set(this.slowKey());
        this.model.dismiss(sw.id);
    }
  }
}
