import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';

import type { ThinkingPart } from './chat-state';
import { COPY } from './copy';
import { LiveClock, formatDuration } from './live-clock';
import { ViewPrefs } from './view-prefs';

/** The tail keeps this many characters: enough for three wrapped lines, cheap to paint. */
export const TAIL_CHARS = 480;

/** The last few lines of a streaming segment (spec 4.4): the block shows three. */
export function thinkingTail(text: string): string {
  const lines = text.replace(/\s+$/, '').split('\n');
  const last = lines.slice(-3).join('\n');
  return last.length > TAIL_CHARS ? last.slice(-TAIL_CHARS) : last;
}

/** The header words of one segment (C-THINK-1, -2, -3). */
export function thinkingLabel(part: ThinkingPart, now: number): string {
  if (part.endedAt === null) return COPY['C-THINK-1'](formatDuration(now - part.startedAt));
  const d = formatDuration(part.durationMs ?? part.endedAt - part.startedAt);
  return part.stopped ? COPY['C-THINK-3'](d) : COPY['C-THINK-2'](d);
}

/**
 * One thinking segment of an answer, in its place among the parts (spec 4.4,
 * CHAT-THINK). While it streams it is open with a fixed three-line tail that
 * fades at the top, hidden from screen readers. When it ends it folds to
 * "Thought for {d}", a disclosure with the full text. Verbose opens it.
 */
@Component({
  selector: 'app-thinking-block',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[attr.data-live]': 'live()' },
  template: `
    @if (live()) {
      <p class="head">
        <span class="chev turned" aria-hidden="true">
          <svg viewBox="0 0 12 12" width="12" height="12"><path d="M4.5 3 7.5 6 4.5 9" /></svg>
        </span>
        <span>{{ liveLabel() }}</span>
      </p>
    } @else {
      <button
        type="button"
        class="head"
        [attr.aria-expanded]="open()"
        (click)="opened.set(!opened())"
      >
        <span class="chev" [class.turned]="open()" aria-hidden="true">
          <svg viewBox="0 0 12 12" width="12" height="12"><path d="M4.5 3 7.5 6 4.5 9" /></svg>
        </span>
        <span>{{ doneLabel() }}</span>
      </button>
    }
    <!-- One fold for both states: when the segment ends, the tail folds away in 180 ms. -->
    <div class="fold" [class.shut]="!live() && !open()">
      <div class="fold-inner">
        @if (live() || !open()) {
          <div class="tail" aria-hidden="true" dir="auto">
            <div class="tail-text">{{ tail() }}</div>
          </div>
        } @else {
          <div class="body" dir="auto">{{ part().text }}</div>
        }
      </div>
    </div>
  `,
  styles: `
    :host {
      display: block;
      margin: var(--space-1) 0 var(--space-2);
      color: var(--muted);
      font-size: var(--text-sm);
      --think-lh: 1.5;
    }
    .head {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-height: 32px;
      margin: 0;
      padding: 0 var(--space-2) 0 0;
      border: 0;
      background: transparent;
      color: var(--muted);
      font: inherit;
      font-variant-numeric: tabular-nums;
    }
    button.head {
      cursor: pointer;
    }
    button.head:hover {
      color: var(--ink);
    }
    button.head:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
      border-radius: var(--r-tag);
    }
    @media (pointer: coarse) {
      button.head {
        min-height: var(--touch-min);
      }
    }
    .chev {
      display: inline-grid;
      place-items: center;
      width: 12px;
      transition: transform var(--dur-fast) var(--ease-out);
    }
    .chev svg {
      fill: none;
      stroke: currentColor;
      stroke-width: 1.5;
      stroke-linecap: round;
      stroke-linejoin: round;
    }
    .chev.turned {
      transform: rotate(90deg);
    }
    .tail {
      height: calc(3 * var(--think-lh) * 1em);
      overflow: hidden;
      padding-left: calc(12px + var(--space-2));
      line-height: var(--think-lh);
      -webkit-mask-image: linear-gradient(
        to bottom,
        transparent 0,
        #000 calc(var(--think-lh) * 1em)
      );
      mask-image: linear-gradient(to bottom, transparent 0, #000 calc(var(--think-lh) * 1em));
      display: flex;
      flex-direction: column;
      justify-content: flex-end;
    }
    .tail-text {
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
    .fold {
      display: grid;
      grid-template-rows: 1fr;
      transition: grid-template-rows 180ms var(--ease-out);
    }
    .fold.shut {
      grid-template-rows: 0fr;
    }
    .fold-inner {
      min-height: 0;
      overflow: hidden;
    }
    .body {
      margin: var(--space-1) 0 var(--space-2);
      padding-left: calc(12px + var(--space-2));
      line-height: var(--think-lh);
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
    @media (prefers-reduced-motion: reduce) {
      .fold,
      .chev {
        transition: none;
      }
    }
  `,
})
export class ThinkingBlock {
  readonly part = input.required<ThinkingPart>();
  /** The answer still streams: an open segment shows its live tail. */
  readonly streaming = input(false);

  private readonly clock = inject(LiveClock);
  private readonly prefs = inject(ViewPrefs);
  protected readonly opened = signal(false);

  protected readonly live = computed(() => this.streaming() && this.part().endedAt === null);
  protected readonly open = computed(() => this.opened() || this.prefs.verbose());
  protected readonly tail = computed(() => thinkingTail(this.part().text));
  /** Reads the ticker only while live: a finished block never re-renders on the tick. */
  protected readonly liveLabel = computed(() => thinkingLabel(this.part(), this.clock.second()));
  protected readonly doneLabel = computed(() => thinkingLabel(this.part(), 0));
}
