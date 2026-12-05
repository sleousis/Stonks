/**
 * The sample day's replay clock, in the logo's motion grammar: a step
 * (220 ms) to each tape row's time, a pause (500 ms) while it prints, a
 * longer red hold on the halt, then the one climb (800 ms) to Now and the
 * square last print (120 ms). Pure functions: the page, the strip, the
 * tape and the background all read the same state from one clock.
 */

/** The sample session on the strip's rail: 14:30 pre-open to 22:45 next run. */
const START_MIN = 14 * 60 + 30;
const SPAN_MIN = 495;

/** A time of day (`HH:MM[:SS]`) as a fraction of the sample session. */
export function dayFrac(hms: string): number {
  const [h = 0, m = 0, s = 0] = hms.split(':').map(Number);
  return (h * 60 + m + s / 60 - START_MIN) / SPAN_MIN;
}

/** A session fraction back to `HH:MM`. */
export function clockLabel(frac: number): string {
  const total = Math.round(START_MIN + frac * SPAN_MIN);
  const h = Math.floor(total / 60);
  const m = total % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
}

export const T_OPEN = dayFrac('15:30');
export const T_NOW = dayFrac('18:42');
export const T_CLOSE = dayFrac('22:00');

/** Grammar timings in ms. */
export const STEP = 220;
export const PAUSE = 500;
export const HALT_HOLD = 1300;
export const CLIMB = 800;
export const PRINT = 120;
export const LEAD_IN = 450;

/** A CSS cubic-bezier as a function of x in 0..1. */
export function cubicBezier(x1: number, y1: number, x2: number, y2: number): (x: number) => number {
  const cx = 3 * x1;
  const bx = 3 * (x2 - x1) - cx;
  const ax = 1 - cx - bx;
  const cy = 3 * y1;
  const by = 3 * (y2 - y1) - cy;
  const ay = 1 - cy - by;
  const sx = (t: number) => ((ax * t + bx) * t + cx) * t;
  const sy = (t: number) => ((ay * t + by) * t + cy) * t;
  const dx = (t: number) => (3 * ax * t + 2 * bx) * t + cx;
  return (x) => {
    if (x <= 0) return 0;
    if (x >= 1) return 1;
    let t = x;
    for (let i = 0; i < 8; i++) {
      const d = dx(t);
      if (Math.abs(d) < 1e-6) break;
      t -= (sx(t) - x) / d;
    }
    return sy(Math.min(1, Math.max(0, t)));
  };
}

export const easeStep = cubicBezier(0.7, 0, 0.2, 1);
export const easeClimb = cubicBezier(0.16, 1, 0.3, 1);

type Key =
  | { kind: 'step'; start: number; dur: number; from: number; to: number; row: number }
  | { kind: 'hold'; start: number; dur: number; at: number; row: number; halt: boolean }
  | { kind: 'climb'; start: number; dur: number; from: number; to: number }
  | { kind: 'print'; start: number; dur: number };

/** What the replay shows at one moment. */
export interface ReplayState {
  /** Session fraction where Now stands, 0..1. */
  day: number;
  /** 0..1 while the halt row holds. */
  halt: number;
  /** Index of the last row printed, -1 before the first. */
  printed: number;
  /** 0..1 of the square last print. */
  print: number;
  /** True once the day has fully printed. */
  done: boolean;
}

export interface Replay {
  readonly total: number;
  readonly rowTimes: readonly number[];
  readonly haltIndex: number;
  at(ms: number): ReplayState;
}

/** Builds the replay for rows at these times (`HH:MM:SS`), the halt at `haltIndex`. */
export function buildReplay(times: readonly string[], haltIndex: number): Replay {
  const rowTimes = times.map(dayFrac);
  const keys: Key[] = [];
  let at = LEAD_IN;
  let from = 0;
  rowTimes.forEach((t, row) => {
    keys.push({ kind: 'step', start: at, dur: STEP, from, to: t, row });
    at += STEP;
    from = t;
    const halt = row === haltIndex;
    const dur = halt ? HALT_HOLD : PAUSE;
    keys.push({ kind: 'hold', start: at, dur, at: t, row, halt });
    at += dur;
  });
  keys.push({ kind: 'climb', start: at, dur: CLIMB, from, to: T_NOW });
  at += CLIMB;
  keys.push({ kind: 'print', start: at, dur: PRINT });
  at += PRINT;
  const total = at;

  return {
    total,
    rowTimes,
    haltIndex,
    at(ms: number): ReplayState {
      let day = 0;
      let halt = 0;
      let printed = -1;
      let print = 0;
      for (const k of keys) {
        if (ms < k.start) break;
        const p = Math.min(1, (ms - k.start) / k.dur);
        if (k.kind === 'step') {
          day = k.from + (k.to - k.from) * easeStep(p);
          if (p >= 1) printed = k.row;
        } else if (k.kind === 'hold') {
          day = k.at;
          printed = k.row;
          // Red steps in over 120 ms, holds, and steps out over the last 220 ms.
          if (k.halt) halt = Math.max(0, Math.min(1, (p * k.dur) / 120, ((1 - p) * k.dur) / 220));
        } else if (k.kind === 'climb') {
          day = k.from + (k.to - k.from) * easeClimb(p);
        } else {
          print = p;
        }
      }
      const done = ms >= total;
      return { day, halt, printed, print: done ? 1 : print, done };
    },
  };
}
