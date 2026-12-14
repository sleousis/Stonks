import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  booleanAttribute,
  computed,
  effect,
  inject,
  input,
  signal,
  untracked,
} from '@angular/core';

/** One fold or one landing of a flap; matches the `--dur-flap` token. */
export const FLAP_HALF_MS = 90;
/** The pause between neighbouring cells, left to right. */
export const FLAP_STAGGER_MS = 25;

/** Only digits (and the privacy dots) get a cell of their own. */
const CELL = /[\p{Nd}•]/u;
/** Punctuation sits between cells at full size; anything else is a unit. */
const SEPARATOR = /[\s,.:'’\u00a0\u202f]/u;

export interface FlapCell {
  /** The character shown at rest. */
  readonly ch: string;
  /** The character it flips from ('' for a blank cell). */
  readonly prev: string;
  /** No cell, never flips: a comma, point or space, or a unit. */
  readonly sep: boolean;
  /** A currency code, symbol, sign or percent: set small beside the cells. */
  readonly unit: boolean;
  /** Part of the smaller cents. */
  readonly minor: boolean;
  /** Flipping now; the layers settle into one glyph afterwards. */
  readonly flipping: boolean;
  /** Bumped on every flip so the animation restarts. */
  readonly gen: number;
  /** Stagger delay in ms. */
  readonly delay: number;
}

/** Split into characters, keeping a run of unit characters ("US$", "CHF")
 *  as one piece so a currency code reads as a word, not spaced letters. */
function units(text: string): string[] {
  const out: string[] = [];
  for (const ch of text) {
    const last = out[out.length - 1];
    const isUnit = (c: string) => !CELL.test(c) && !SEPARATOR.test(c);
    if (last !== undefined && isUnit(ch) && [...last].every(isUnit)) out[out.length - 1] += ch;
    else out.push(ch);
  }
  return out;
}

/**
 * Lay `next` over `before`, right aligned like a board, and mark the cells
 * whose character changed. Only digits sit in cells; separators and units
 * (US$, €, %, a sign) never flip. The delay counts only the
 * flipping cells, left to right, so a change in the cents does not wait for
 * the whole row.
 */
export function flapCells(
  before: readonly FlapCell[],
  main: string,
  minor: string,
  gen: number,
): FlapCell[] {
  const chars = units(main).map((ch) => ({ ch, minor: false }));
  chars.push(...units(minor).map((ch) => ({ ch, minor: true })));
  const offset = chars.length - before.length;
  let rank = 0;
  return chars.map(({ ch, minor: isMinor }, i) => {
    const old = before[i - offset];
    const prev = old ? old.ch : '';
    const sep = !CELL.test(ch);
    const flipping = !sep && prev !== ch;
    const cell: FlapCell = {
      ch,
      prev,
      sep,
      unit: sep && !SEPARATOR.test(ch),
      minor: isMinor,
      flipping,
      gen: flipping ? gen : (old?.gen ?? 0),
      delay: flipping ? rank * FLAP_STAGGER_MS : 0,
    };
    if (flipping) rank += 1;
    return cell;
  });
}

/**
 * A headline figure as split-flap board cells: one cell per digit, a
 * hairline across the middle, light on paper and dark on the ink chrome
 * (`ink`). A changed character flips: the top half folds down in 90 ms, the
 * new bottom half lands in 90 ms, 25 ms apart left to right. Reduced motion
 * crossfades in 120 ms. The first figure prints in from blank cells unless
 * `[print]="false"`.
 *
 * The glyphs are drawn from attributes, so the element's text is just the
 * one label screen readers hear (the whole figure, or `label`).
 *
 * Headline figures only: never inside a table, a list or a tape.
 *
 *   <app-flap-figure [value]="'$12,480'" [minor]="'.42'" label="Value $12,480.42" />
 */
@Component({
  selector: 'app-flap-figure',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flap-figure', '[class.ink]': 'ink()' },
  template: `
    <span class="visually-hidden">{{ spoken() }}</span>
    <span class="board" aria-hidden="true">
      @for (c of cells(); track $index) {
        @if (c.sep) {
          <span
            class="sep"
            [class.unit]="c.unit"
            [class.minor]="c.minor"
            [attr.data-ch]="c.ch"
          ></span>
        } @else {
          <span class="cell" [class.minor]="c.minor" [style.--d.ms]="c.delay">
            @if (c.flipping) {
              @for (g of [c.gen]; track g) {
                <span class="g top" [attr.data-ch]="c.ch"></span>
                <span class="g bottom" [attr.data-ch]="c.prev"></span>
                <span class="g top fold" [attr.data-ch]="c.prev"></span>
                <span class="g bottom land" [attr.data-ch]="c.ch"></span>
                <span class="g fade-out" [attr.data-ch]="c.prev"></span>
                <span class="g fade-in" [attr.data-ch]="c.ch"></span>
              }
            } @else {
              <span class="g" [attr.data-ch]="c.ch"></span>
            }
          </span>
        }
      }
    </span>
  `,
  styles: `
    /* Size comes from the host's font size: a cell is 0.66em by 1.2em. */
    :host {
      --flap-top: var(--raise);
      --flap-bottom: color-mix(in srgb, var(--sunk) 60%, var(--raise));
      --flap-edge: var(--rule);
      --flap-split: color-mix(in srgb, var(--ink) 14%, transparent);
      display: inline-block;
      max-width: 100%;
      font-family: var(--font-figure);
      font-weight: var(--weight-figure);
      font-variant-numeric: tabular-nums lining-nums;
      font-synthesis: none;
      line-height: 1;
      vertical-align: bottom;
    }
    /* On the ink chrome: dark cells, chrome ink. */
    :host(.ink) {
      --flap-top: var(--chrome-2);
      --flap-bottom: color-mix(in srgb, var(--chrome-2) 70%, var(--chrome));
      --flap-edge: var(--chrome-rule);
      --flap-split: var(--chrome-split);
      color: var(--chrome-ink);
    }
    .board {
      display: inline-flex;
      align-items: flex-end;
      gap: 0.05em;
      white-space: nowrap;
    }
    .cell {
      position: relative;
      flex: none;
      width: 0.66em;
      height: 1.2em;
      border-radius: 2px;
      background: linear-gradient(var(--flap-top) 50%, var(--flap-bottom) 50%);
      box-shadow: inset 0 0 0 1px var(--flap-edge);
      perspective: 4em;
    }
    /* The hairline where the two halves meet. */
    .cell::after {
      content: '';
      position: absolute;
      z-index: var(--z-float);
      inset: calc(50% - 0.5px) 1px auto;
      height: 1px;
      background: var(--flap-split);
    }
    .cell.minor,
    .sep.minor {
      font-size: max(var(--text-2xs), 0.6em);
    }
    .sep {
      flex: none;
      padding: 0 0.02em;
      line-height: 1.2;
    }
    /* Currency, sign and percent: one small label set flush with the top
       of the cells, untracked, so the digits carry the board. */
    .sep.unit {
      align-self: flex-start;
      padding: 0 0.12em 0 0;
      font-size: max(var(--text-2xs), 0.5em);
      letter-spacing: 0;
      line-height: 0.8;
    }
    .sep.unit.minor {
      font-size: max(var(--text-2xs), 0.3em);
    }
    .sep::before,
    .g::before {
      content: attr(data-ch);
    }
    .g {
      position: absolute;
      inset: 0;
      display: grid;
      place-items: center;
      line-height: 1;
      border-radius: inherit;
      backface-visibility: hidden;
    }
    /* Halves: each layer clips to its half and paints its own face, so a
       folding half hides what sits behind it. */
    .top {
      clip-path: inset(0 0 50% 0);
      background: var(--flap-top);
      box-shadow: inset 0 0 0 1px var(--flap-edge);
    }
    .bottom {
      clip-path: inset(50% 0 0 0);
      background: var(--flap-bottom);
      box-shadow: inset 0 0 0 1px var(--flap-edge);
    }
    .fold {
      animation: fold var(--dur-flap) cubic-bezier(0.55, 0, 1, 0.45) both;
      animation-delay: var(--d, 0ms);
    }
    .land {
      animation: land var(--dur-flap) cubic-bezier(0, 0.55, 0.45, 1) both;
      animation-delay: calc(var(--d, 0ms) + var(--dur-flap));
    }
    .fade-out,
    .fade-in {
      display: none;
    }
    @keyframes fold {
      from {
        transform: rotateX(0deg);
      }
      to {
        transform: rotateX(-90deg);
      }
    }
    @keyframes land {
      from {
        transform: rotateX(90deg);
      }
      to {
        transform: rotateX(0deg);
      }
    }
    /* Reduced motion: no fold, a 120ms crossfade of the whole character. */
    @media (prefers-reduced-motion: reduce) {
      .top,
      .bottom {
        display: none;
      }
      .fade-out,
      .fade-in {
        display: grid;
        animation: fade-out 120ms linear both;
        /* The global reduced-motion rule would cut this to nothing. */
        animation-duration: 120ms !important;
      }
      .fade-in {
        animation-name: fade-in;
      }
    }
    @keyframes fade-out {
      to {
        opacity: 0;
      }
    }
    @keyframes fade-in {
      from {
        opacity: 0;
      }
    }
  `,
})
export class FlapFigure {
  /** The figure, formatted ("$12,480"). */
  readonly value = input<string | null>(null);
  /** Smaller trailing part in the same ink, such as the cents (".42"). */
  readonly minor = input<string | null>(null);
  /** What screen readers hear; defaults to the figure itself. */
  readonly label = input<string | null>(null);
  /** Dark cells for the ink chrome. */
  readonly ink = input(false, { transform: booleanAttribute });
  /** Print the first figure in from blank cells. */
  readonly print = input(true, { transform: booleanAttribute });

  protected readonly cells = signal<FlapCell[]>([]);
  protected readonly spoken = computed(
    () => this.label() ?? `${this.value() ?? ''}${this.minor() ?? ''}`,
  );

  private gen = 0;
  private settle: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.settle));
    effect(() => {
      const main = this.value() ?? '';
      const minor = this.minor() ?? '';
      untracked(() => this.show(main, minor));
    });
  }

  private show(main: string, minor: string): void {
    const before = this.cells();
    const first = this.gen === 0;
    this.gen += 1;
    let next = flapCells(before, main, minor, this.gen);
    if (first && !this.print()) next = next.map((c) => ({ ...c, flipping: false }));
    this.cells.set(next);

    clearTimeout(this.settle);
    const flips = next.filter((c) => c.flipping);
    if (!flips.length) return;
    const last = Math.max(...flips.map((c) => c.delay));
    this.settle = setTimeout(
      () => this.cells.update((cells) => cells.map((c) => ({ ...c, flipping: false }))),
      last + 2 * FLAP_HALF_MS + 40,
    );
  }
}
