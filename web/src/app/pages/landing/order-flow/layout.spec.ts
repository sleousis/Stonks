import { MAX_MASKS, type Box, computeLayout, stillFrame } from './layout';
import { T_NOW, dayFrac } from './replay';

describe('flow layout', () => {
  const masks: Box[] = Array.from({ length: 20 }, (_, i) => [i, i, 10, 10] as const);
  const layout = computeLayout({
    width: 1440,
    height: 400,
    railX: 200,
    railW: 1000,
    leadBottom: 230,
    band: 150,
    masks,
  });

  it('lays the line on the strip rail: flat, a step at the open, a climb to Now', () => {
    const [pre, open, step, last, top] = layout.points;
    expect(pre[0]).toBe(200);
    expect(pre[1]).toBe(open[1]);
    expect(step[1]).toBeLessThan(open[1]);
    expect(last[0]).toBeCloseTo(200 + dayFrac('17:15:22') * 1000);
    expect(top[1]).toBeLessThan(last[1]);
    expect(top[0] + layout.square).toBeCloseTo(200 + T_NOW * 1000);
    // The line sits in the band under the lead, never over it.
    expect(top[1] - layout.square).toBeGreaterThan(230);
    expect(layout.phone).toBe(false);
  });

  it('keeps no more masks than the shader takes, the first ones first', () => {
    expect(layout.masks).toHaveLength(MAX_MASKS);
    expect(layout.masks[0]).toEqual([0, 0, 10, 10]);
  });

  it('draws the same day as a still SVG frame', () => {
    const f = stillFrame(layout, [dayFrac('15:30'), dayFrac('16:04:17')], 1);
    expect(f.viewBox).toBe('0 0 1440 400');
    expect(f.line.startsWith('M200.0 ')).toBe(true);
    expect(f.ticks.map((t) => t.halt)).toEqual([false, true]);
    expect(f.future.x2).toBeGreaterThan(f.future.x1);
  });

  it('uses a smaller line on phones', () => {
    const phone = computeLayout({
      width: 390,
      height: 700,
      railX: 16,
      railW: 358,
      leadBottom: 220,
      band: 116,
      masks: [],
    });
    expect(phone.phone).toBe(true);
    expect(phone.rise1 + phone.rise2).toBeLessThan(layout.rise1 + layout.rise2);
  });
});
