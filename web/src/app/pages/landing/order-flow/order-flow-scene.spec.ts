import { parseColor, webglSupported } from './order-flow-scene';

describe('OrderFlowScene helpers', () => {
  it('reads token colours as sRGB without colour management', () => {
    const c = parseColor('#2a3ee0');
    expect([c.x, c.y, c.z].map((v) => Math.round(v * 255))).toEqual([42, 62, 224]);
    const short = parseColor(' #fff ');
    expect(short.x).toBe(1);
    const rgb = parseColor('rgb(14 17 22)');
    expect(Math.round(rgb.z * 255)).toBe(22);
    const fallback = parseColor('', [0.5, 0.5, 0.5]);
    expect(fallback.y).toBe(0.5);
  });

  it('reports no WebGL where there is none', () => {
    const doc = {
      createElement: () => ({ getContext: () => null }),
    } as unknown as Document;
    expect(webglSupported(doc)).toBe(false);
    const broken = {
      createElement: () => {
        throw new Error('no canvas');
      },
    } as unknown as Document;
    expect(webglSupported(broken)).toBe(false);
  });
});
