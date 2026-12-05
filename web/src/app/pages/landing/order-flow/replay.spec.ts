import {
  CLIMB,
  HALT_HOLD,
  LEAD_IN,
  PAUSE,
  PRINT,
  STEP,
  T_NOW,
  T_OPEN,
  buildReplay,
  clockLabel,
  cubicBezier,
  dayFrac,
} from './replay';

describe('replay clock', () => {
  const times = ['15:12:04', '15:30:00', '16:04:17', '17:15:22'];
  const replay = buildReplay(times, 2);

  it('maps the sample session onto 0..1 and back', () => {
    expect(dayFrac('14:30')).toBe(0);
    expect(dayFrac('22:45')).toBeCloseTo(1);
    expect(T_OPEN).toBeCloseTo(60 / 495);
    expect(clockLabel(T_NOW)).toBe('18:42');
    expect(clockLabel(0)).toBe('14:30');
  });

  it('eases like CSS, ending exactly on 0 and 1', () => {
    const ease = cubicBezier(0.7, 0, 0.2, 1);
    expect(ease(0)).toBe(0);
    expect(ease(1)).toBe(1);
    expect(ease(0.25)).toBeLessThan(ease(0.75));
    // CSS ease-in-out is symmetric: half way in time is half way in value.
    expect(cubicBezier(0.42, 0, 0.58, 1)(0.5)).toBeCloseTo(0.5, 5);
  });

  it('steps, pauses on every row, holds longer on the halt, then climbs to Now', () => {
    expect(replay.total).toBe(LEAD_IN + 4 * STEP + 3 * PAUSE + HALT_HOLD + CLIMB + PRINT);
    expect(replay.at(0)).toMatchObject({ day: 0, printed: -1, done: false });
    // After the first step and part of its pause: the first row has printed.
    const first = replay.at(LEAD_IN + STEP + 100);
    expect(first.printed).toBe(0);
    expect(first.day).toBeCloseTo(dayFrac('15:12:04'));
    // Inside the halt's hold: the session reads red.
    const haltAt = LEAD_IN + 3 * STEP + 2 * PAUSE + HALT_HOLD / 2;
    expect(replay.at(haltAt)).toMatchObject({ printed: 2, halt: 1 });
    expect(replay.at(LEAD_IN + STEP + 100).halt).toBe(0);
  });

  it('settles on Now with the square printed', () => {
    const end = replay.at(replay.total);
    expect(end).toMatchObject({ printed: 3, print: 1, done: true, halt: 0 });
    expect(end.day).toBeCloseTo(T_NOW);
    expect(replay.at(Infinity)).toEqual(end);
  });

  it('never moves Now backwards while it replays', () => {
    let last = -1;
    for (let ms = 0; ms <= replay.total; ms += 16) {
      const { day } = replay.at(ms);
      expect(day).toBeGreaterThanOrEqual(last - 1e-9);
      last = day;
    }
  });
});
