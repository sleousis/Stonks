import type { FlowBlock, FlowDocument } from '../../../../api/models';
import { CATALOGUE, dipFlow } from '../../../../../testing/block-fixtures';
import { LANES, stepLanes } from '../flow-model';
import { type MapLayout, type Rect, NODE_H, NODE_W, layoutFlow, layoutFlowDown } from './layout';

/** A small seeded random source, so the 50 flows are the same on every run. */
function random(seed: number): () => number {
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6d2b79f5) >>> 0;
    let x = s;
    x = Math.imul(x ^ (x >>> 15), x | 1);
    x ^= x + Math.imul(x ^ (x >>> 7), x | 61);
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
  };
}

const OFFERED = CATALOGUE.blocks.filter((b) => b.offered);
const of = (lane: string) => OFFERED.filter((b) => b.lane === lane);

/**
 * A flow of `size` blocks, connected the way the Add button connects them:
 * lists first, then measures that read a list, rules over measures, Hold,
 * How much and Holdings. Some blocks are left unconnected on purpose.
 */
function generated(seed: number, size: number): FlowDocument {
  const r = random(seed);
  const pick = <T>(xs: readonly T[]): T => xs[Math.floor(r() * xs.length)];
  const blocks: FlowBlock[] = [];
  const lists: string[] = [];
  const numbers: string[] = [];
  const rules: string[] = [];
  const lists_n = 1 + Math.floor(r() * 2);
  for (let i = 0; i < lists_n && blocks.length < size; i++) {
    const id = `n${i}`;
    blocks.push({ id, kind: pick(of('choose_from')).kind, v: 1 });
    lists.push(id);
  }
  const tail = 3;
  const measures = Math.max(0, Math.floor((size - blocks.length - tail) * (0.55 + r() * 0.3)));
  for (let i = 0; i < measures; i++) {
    const id = `m${i}`;
    const loose = r() < 0.1;
    blocks.push({
      id,
      kind: pick(of('measure')).kind,
      v: 1,
      ...(loose || !lists.length ? {} : { in: { prices: pick(lists) } }),
    });
    numbers.push(id);
  }
  while (blocks.length < size - tail) {
    const id = `w${rules.length}`;
    const a = numbers.length ? pick(numbers) : null;
    const b = numbers.length ? pick(numbers) : null;
    blocks.push({
      id,
      kind: 'decide.when',
      v: 1,
      ...(a && b && r() > 0.1 ? { in: { [a]: a, [b]: b }, set: { all: [[a, '<', b]] } } : {}),
    });
    rules.push(id);
  }
  if (blocks.length < size) {
    blocks.push({
      id: 'hold',
      kind: 'decide.hold',
      v: 1,
      in: {
        ...(lists[0] ? { names: lists[0] } : {}),
        ...(rules[0] ? { buy: rules[0] } : {}),
        ...(rules[1] ? { sell: rules[1] } : {}),
        ...(numbers[0] ? { rank: numbers[0] } : {}),
      },
    });
  }
  if (blocks.length < size)
    blocks.push({ id: 'size', kind: 'size.equal', v: 1, in: { picks: 'hold' } });
  if (blocks.length < size)
    blocks.push({ id: 'out', kind: 'targets', v: 1, in: { weights: 'size' } });
  // The document keeps blocks in any order: the map must not depend on it.
  for (let i = blocks.length - 1; i > 0; i--) {
    const j = Math.floor(r() * (i + 1));
    [blocks[i], blocks[j]] = [blocks[j], blocks[i]];
  }
  return { format: 'stonks.flow', version: 1, name: `Generated ${seed}`, blocks };
}

/** The 50 flows of REQ-FLOW-MAP-1: sizes from 1 to 100 blocks. */
const FLOWS = Array.from({ length: 50 }, (_, i) =>
  generated(1000 + i, i === 49 ? 100 : 1 + Math.floor((i * 99) / 49)),
);

function overlap(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

function inside(inner: Rect, outer: Rect): boolean {
  return (
    inner.x >= outer.x &&
    inner.y >= outer.y &&
    inner.x + inner.w <= outer.x + outer.w &&
    inner.y + inner.h <= outer.y + outer.h
  );
}

function problems(doc: FlowDocument, map: MapLayout): string[] {
  const out: string[] = [];
  const ids = (doc.blocks ?? []).map((b) => b.id).sort();
  if (JSON.stringify(map.nodes.map((n) => n.id).sort()) !== JSON.stringify(ids)) {
    out.push('not every block is drawn once');
  }
  const page: Rect = { x: 0, y: 0, w: map.width, h: map.height };
  const boxes: { what: string; rect: Rect }[] = [
    ...map.nodes.map((n) => ({ what: `block ${n.id}`, rect: n as Rect })),
    ...map.lanes.map((l) => ({ what: `Add in ${l.lane}`, rect: l.add })),
  ];
  for (let i = 0; i < boxes.length; i++) {
    if (!inside(boxes[i].rect, page)) out.push(`${boxes[i].what} is off the map`);
    for (let j = i + 1; j < boxes.length; j++) {
      if (overlap(boxes[i].rect, boxes[j].rect)) {
        out.push(`${boxes[i].what} overlaps ${boxes[j].what}`);
      }
    }
  }
  // The five lanes run left to right, side by side, and each block sits in its own.
  expect(map.lanes.map((l) => l.lane)).toEqual([...LANES]);
  for (let i = 1; i < map.lanes.length; i++) {
    if (map.lanes[i].x < map.lanes[i - 1].x + map.lanes[i - 1].w) out.push('lanes overlap');
  }
  for (const n of map.nodes) {
    const lane = map.lanes.find((l) => l.lane === n.lane)!;
    if (!inside(n, { x: lane.x, y: 0, w: lane.w, h: map.height })) {
      out.push(`block ${n.id} is outside its lane`);
    }
  }
  return out;
}

describe('the map layout (REQ-FLOW-MAP-1)', () => {
  it('lays out 50 generated flows of 1 to 100 blocks with no block overlapping another', () => {
    expect(FLOWS.at(-1)!.blocks!.length).toBe(100);
    for (const doc of FLOWS) {
      const map = layoutFlow(doc, CATALOGUE);
      expect(problems(doc, map), doc.name).toEqual([]);
    }
  });

  it('puts each block in the lane of its kind, in the order the strategy works', () => {
    const map = layoutFlow(dipFlow().document, CATALOGUE);
    const lane = (id: string) => map.nodes.find((n) => n.id === id)!.lane;
    expect(lane('names')).toBe('choose_from');
    expect(lane('rsi14')).toBe('measure');
    expect(lane('buy')).toBe('decide');
    expect(lane('size')).toBe('how_much');
    expect(lane('out')).toBe('holdings');
    const x = (id: string) => map.nodes.find((n) => n.id === id)!.x;
    expect(x('names')).toBeLessThan(x('rsi14'));
    // Hold reads the rules, so it stands in a column after them in the same lane.
    expect(x('buy')).toBe(x('sell'));
    expect(x('buy')).toBeLessThan(x('hold'));
    expect(x('hold')).toBeLessThan(x('size'));
    // Buy before sell, the order the step list reads.
    const y = (id: string) => map.nodes.find((n) => n.id === id)!.y;
    expect(y('buy')).toBeLessThan(y('sell'));
    expect(map.nodes.every((n) => n.w === NODE_W && n.h === NODE_H)).toBe(true);
  });

  it('draws one wire per connection, from the right of the giver to the left of the taker', () => {
    const doc = dipFlow().document;
    const map = layoutFlow(doc, CATALOGUE);
    const count = (doc.blocks ?? []).reduce((n, b) => n + Object.keys(b.in ?? {}).length, 0);
    expect(map.wires).toHaveLength(count);
    const wire = map.wires.find((w) => w.from === 'rsi14' && w.to === 'buy')!;
    const from = map.nodes.find((n) => n.id === 'rsi14')!;
    const to = map.nodes.find((n) => n.id === 'buy')!;
    expect(wire.d.startsWith(`M${from.x + from.w} `)).toBe(true);
    expect(wire.end.x).toBe(to.x);
    expect(wire.end.y).toBeGreaterThan(to.y);
    expect(wire.end.y).toBeLessThan(to.y + to.h);
    // A wire that passes over a column runs above the blocks, never through them.
    const long = map.wires.find((w) => w.from === 'names' && w.to === 'hold')!;
    expect(long.over).toBe(true);
    const top = Math.min(...map.nodes.map((n) => n.y));
    const ys = [...long.d.matchAll(/-?\d+(?:\.\d+)?/g)]
      .map((m) => Number(m[0]))
      .filter((_, i) => i % 2 === 1);
    expect(Math.min(...ys)).toBeLessThan(top);
  });

  it('keeps a lane with no blocks open, with room for its Add button', () => {
    const map = layoutFlow(
      { format: 'stonks.flow', version: 1, name: 'Empty', blocks: [] },
      CATALOGUE,
    );
    expect(map.nodes).toEqual([]);
    expect(map.lanes).toHaveLength(5);
    for (const lane of map.lanes) {
      expect(lane.w).toBeGreaterThanOrEqual(NODE_W);
      expect(inside(lane.add, { x: lane.x, y: 0, w: lane.w, h: map.height })).toBe(true);
    }
  });

  it('wraps a long lane into more columns so the map stays wide rather than endless', () => {
    const map = layoutFlow(FLOWS.at(-1)!, CATALOGUE);
    const measure = map.nodes.filter((n) => n.lane === 'measure');
    expect(new Set(measure.map((n) => n.x)).size).toBeGreaterThan(1);
    const rows = Math.max(...measure.map((n) => n.row)) + 1;
    expect(rows).toBeLessThanOrEqual(10);
  });

  it('reads in the same order as the step list, lane by lane and top to bottom', () => {
    const doc = dipFlow().document;
    const map = layoutFlow(doc, CATALOGUE);
    const steps = stepLanes(doc, CATALOGUE).flatMap((l) => l.rows.map((r) => r.block.id));
    expect(map.nodes.map((n) => n.id)).toEqual(steps);
  });
});

describe('the phone map layout (REQ-FLOW-PHONE-1)', () => {
  /** Problems of a map that reads top to bottom inside a given width. */
  function downProblems(doc: FlowDocument, map: MapLayout, width: number): string[] {
    const out: string[] = [];
    const ids = (doc.blocks ?? []).map((b) => b.id).sort();
    if (JSON.stringify(map.nodes.map((n) => n.id).sort()) !== JSON.stringify(ids)) {
      out.push('not every block is drawn once');
    }
    if (map.width > width) out.push(`the map is ${map.width} px wide in ${width} px`);
    const page: Rect = { x: 0, y: 0, w: map.width, h: map.height };
    const boxes: { what: string; rect: Rect }[] = [
      ...map.nodes.map((n) => ({ what: `block ${n.id}`, rect: n as Rect })),
      ...map.lanes.map((l) => ({ what: `Add in ${l.lane}`, rect: l.add })),
      ...map.lanes.flatMap((l) => (l.foot ? [{ what: 'Sells', rect: l.foot }] : [])),
    ];
    for (let i = 0; i < boxes.length; i++) {
      if (!inside(boxes[i].rect, page)) out.push(`${boxes[i].what} is off the map`);
      for (let j = i + 1; j < boxes.length; j++) {
        if (overlap(boxes[i].rect, boxes[j].rect)) {
          out.push(`${boxes[i].what} overlaps ${boxes[j].what}`);
        }
      }
    }
    // The five lanes run top to bottom, one under the other, and each block sits in its own.
    expect(map.lanes.map((l) => l.lane)).toEqual([...LANES]);
    for (let i = 1; i < map.lanes.length; i++) {
      if (map.lanes[i].y < map.lanes[i - 1].y + map.lanes[i - 1].h) out.push('lanes overlap');
    }
    for (const n of map.nodes) {
      const lane = map.lanes.find((l) => l.lane === n.lane)!;
      if (!inside(n, { x: 0, y: lane.y, w: map.width, h: lane.h })) {
        out.push(`block ${n.id} is outside its lane`);
      }
    }
    return out;
  }

  it('lays out the same 50 flows top to bottom with no overlap and no sideways scroll', () => {
    for (const width of [300, 343, 520, 720]) {
      for (const doc of FLOWS) {
        const map = layoutFlowDown(doc, CATALOGUE, width);
        expect(downProblems(doc, map, width), `${doc.name} at ${width}`).toEqual([]);
      }
    }
  });

  it('keeps no room for Add in a lane that takes no more blocks', () => {
    const doc = dipFlow().document;
    const all = layoutFlowDown(doc, CATALOGUE, 343);
    const some = layoutFlowDown(doc, CATALOGUE, 343, (lane) => lane !== 'holdings');
    const holdings = some.lanes.find((l) => l.lane === 'holdings')!;
    expect(holdings.add.h).toBe(0);
    expect(some.height).toBeLessThan(all.height);
  });

  it('keeps blocks wide enough to read on the narrowest phone', () => {
    const map = layoutFlowDown(FLOWS.at(-1)!, CATALOGUE, 300);
    expect(Math.min(...map.nodes.map((n) => n.w))).toBeGreaterThanOrEqual(220);
    expect(Math.min(...map.nodes.map((n) => n.h))).toBeGreaterThanOrEqual(44);
  });

  it('reads in the same order as the step list, lane by lane and top to bottom', () => {
    const doc = dipFlow().document;
    const map = layoutFlowDown(doc, CATALOGUE, 343);
    const steps = stepLanes(doc, CATALOGUE).flatMap((l) => l.rows.map((r) => r.block.id));
    expect(map.nodes.map((n) => n.id)).toEqual(steps);
    const ys = map.nodes.map((n) => n.y);
    expect([...ys].sort((a, b) => a - b)).toEqual(ys);
  });

  it('runs every wire in the gutter on the left, never through a block', () => {
    const doc = dipFlow().document;
    const map = layoutFlowDown(doc, CATALOGUE, 343);
    const count = (doc.blocks ?? []).reduce((n, b) => n + Object.keys(b.in ?? {}).length, 0);
    expect(map.wires).toHaveLength(count);
    const left = Math.min(...map.nodes.map((n) => n.x));
    for (const w of map.wires) {
      const xs = [...w.d.matchAll(/-?\d+(?:\.\d+)?/g)]
        .map((m) => Number(m[0]))
        .filter((_, i) => i % 2 === 0);
      expect(Math.max(...xs), `${w.from} to ${w.to}`).toBeLessThanOrEqual(left);
      const to = map.nodes.find((n) => n.id === w.to)!;
      expect(w.end.x).toBe(to.x);
      expect(w.end.y).toBeGreaterThan(to.y);
      expect(w.end.y).toBeLessThan(to.y + to.h);
    }
  });
});
