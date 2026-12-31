import { MapCamera, fitZoom, nextZoom } from './camera';
import { targetAt } from './connecting';
import { layoutFlow } from './layout';
import { findBlocks } from './map-tools';
import { CATALOGUE, dipFlow } from '../../../../../testing/block-fixtures';
import { placesFor } from '../connect';

describe('looking around the map (REQ-FLOW-MAP-5)', () => {
  it('fits a large map and never blows up a small one', () => {
    expect(fitZoom({ w: 3000, h: 1000 }, { w: 1008, h: 700 })).toBeCloseTo(1 / 3);
    expect(fitZoom({ w: 400, h: 300 }, { w: 1000, h: 700 })).toBe(1);
    expect(fitZoom({ w: 90000, h: 300 }, { w: 1000, h: 700 })).toBe(0.2);
    expect(fitZoom({ w: 0, h: 0 }, { w: 1000, h: 700 })).toBe(1);
  });

  it('steps to the next size from any size a pinch left', () => {
    expect(nextZoom(0.72, 1)).toBe(0.8);
    expect(nextZoom(0.72, -1)).toBe(0.65);
    expect(nextZoom(1, 1)).toBe(1);
    expect(nextZoom(0.2, -1)).toBe(0.25);
  });

  it('finds a block by name first, then by what it does, with or without accents', () => {
    const all = [
      { id: 'a', name: 'Price', sentence: 'The last price.', lane: 'Measure' },
      { id: 'b', name: 'Average price', sentence: 'Over 50 days.', lane: 'Measure' },
      { id: 'c', name: 'Μέση τιμή', sentence: 'Για 50 ημέρες.', lane: 'Μέτρηση' },
      { id: 'd', name: 'Buy when', sentence: 'Price is over 3.', lane: 'Decide' },
    ];
    expect(findBlocks(all, 'price').map((b) => b.id)).toEqual(['a', 'b', 'd']);
    expect(findBlocks(all, 'μεση').map((b) => b.id)).toEqual(['c']);
    expect(findBlocks(all, '  ')).toEqual([]);
  });
});

describe('the size under a wheel or two fingers (REQ-FLOW-SPEED-4)', () => {
  const setup = () => {
    vi.useFakeTimers();
    const camera = new MapCamera();
    const [frame, box, stage] = [0, 1, 2].map(() => document.createElement('div'));
    Object.defineProperties(frame, {
      clientWidth: { value: 1000 },
      clientHeight: { value: 500 },
    });
    camera.attach(frame, box, stage);
    camera.resize(3000, 1000);
    frame.scrollLeft = 600;
    camera.look();
    return { camera, frame, box, stage };
  };
  afterEach(() => vi.useRealTimers());

  it('writes one transform a frame, and the frame scrolls once the hand rests', () => {
    const { camera, frame, box, stage } = setup();
    camera.glideTo(0.9, { x: 500, y: 0 });
    camera.glideTo(camera.wanted() - 0.4, { x: 500, y: 0 });
    expect(stage.style.transform).toBe('');
    vi.advanceTimersByTime(20);
    // The point under the pointer (1100 on the map) is still under it.
    expect(stage.style.transform).toBe('translate(550px) scale(0.5)');
    expect(box.style.width).toBe('3000px');
    expect(frame.scrollLeft).toBe(600);
    vi.advanceTimersByTime(400);
    expect(camera.zoom()).toBeCloseTo(0.5);
    expect(camera.view().x * 0.5 + 500).toBeCloseTo(1100 * 0.5);
    expect(box.style.width).toBe('1500px');
    expect(frame.scrollLeft).toBeCloseTo(50);
    expect(stage.style.transform).toBe('scale(0.5)');
  });

  it('comes to rest at full size, never a hair under it', () => {
    const { camera, stage } = setup();
    camera.glideTo(0.5, { x: 0, y: 0 });
    camera.rest();
    camera.glideTo(0.9999, { x: 0, y: 0 });
    camera.rest();
    expect(camera.zoom()).toBe(1);
    expect(stage.style.transform).toBe('');
  });

  it('a button or a jump right after a wheel starts from where the wheel left it', () => {
    const { camera, frame } = setup();
    camera.glideTo(0.5, { x: 0, y: 0 });
    camera.centre(1500, 500);
    expect(camera.zoom()).toBe(0.5);
    expect(frame.scrollLeft).toBe(250);
  });
});

describe('what is under the pointer', () => {
  const doc = dipFlow().document;
  const map = layoutFlow(doc, CATALOGUE);
  const at = (id: string) => map.nodes.find((n) => n.id === id)!;
  const places = new Map<string, ReturnType<typeof placesFor>>();
  for (const p of placesFor(doc, CATALOGUE, 'rsi14').filter((x) => x.what !== 'off')) {
    places.set(p.to, [...(places.get(p.to) ?? []), p]);
  }

  it('finds the place of a block that fits, the block that does not, and the lane', () => {
    const buy = at('buy');
    const hit = targetAt(map, places, buy.x + 20, buy.y + 90);
    expect(hit.on === 'place' && hit.place.to).toBe('buy');
    const names = at('names');
    expect(targetAt(map, places, names.x + 5, names.y + 5).on).toBe('block');
    expect(targetAt(map, places, names.x + 5, 4)).toEqual({ on: 'lane', lane: 'choose_from' });
    expect(targetAt(map, places, -50, 4).on).toBe('ground');
  });

  it('splits a block with two places into two halves', () => {
    const two = new Map([
      ['hold', placesFor(doc, CATALOGUE, 'buy').map((p) => ({ ...p, what: 'fill' as const }))],
    ]);
    const hold = at('hold');
    const slot = (y: number) => {
      const hit = targetAt(map, two, hold.x + 20, hold.y + y);
      return hit.on === 'place' ? hit.place.input : null;
    };
    expect(slot(4)).toBe('buy');
    expect(slot(40)).toBe('buy');
    expect(slot(110)).toBe('sell');
  });
});
