import type { FlowLayout } from './layout';
import { OrderFlowScene, parseColor, sceneSize } from './order-flow-scene';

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

  it('refuses to start where there is no WebGL 2, so the still frame stays', () => {
    const host = {
      ownerDocument: { createElement: () => ({ getContext: () => null }) },
    } as unknown as HTMLElement;
    const options = {
      rowTimes: [0.1],
      haltIndex: 0,
      colors: { ink: '#000', grey: '#888', line: '#00f', halt: '#f00' },
    };
    expect(() => new OrderFlowScene(host, options)).toThrow('no WebGL 2');
  });

  it('sizes each quality tier: pixel ratio first, then the point count', () => {
    const desk = { phone: false } as FlowLayout;
    expect(sceneSize(desk, 0, 2, false)).toEqual({ dpr: 2, points: 2000 });
    expect(sceneSize(desk, 1, 2, false)).toEqual({ dpr: 1.5, points: 2000 });
    expect(sceneSize(desk, 3, 2, false)).toEqual({ dpr: 1, points: 1333 });
    // Coarse pointers cap at 1.5; phones draw a smaller store and fewer orders.
    expect(sceneSize(desk, 0, 3, true).dpr).toBe(1.5);
    const phone = { phone: true } as FlowLayout;
    expect(sceneSize(phone, 0, 2.625, true)).toEqual({ dpr: 1.125, points: 420 });
    expect(sceneSize(phone, 0, 1, true).dpr).toBe(1);
  });
});
