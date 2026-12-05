import { T_CLOSE, T_NOW, T_OPEN, dayFrac } from './replay';

/** Text boxes the effect must stay light behind, at most this many. */
export const MAX_MASKS = 12;

/** A rectangle in flow-layer CSS pixels: x, y, width, height. */
export type Box = readonly [number, number, number, number];

/** Everything the background needs, in CSS pixels of the flow layer. */
export interface FlowLayout {
  width: number;
  height: number;
  phone: boolean;
  /** The strip's rail: where session time 0..1 sits on x. */
  railX: number;
  railW: number;
  /** Baseline of the rising line, and its two rises. */
  base: number;
  rise1: number;
  rise2: number;
  /** Side of the square last print. */
  square: number;
  /** The line's corners: pre-open, open, the step, the last signal, the top. */
  points: readonly (readonly [number, number])[];
  /** Where the orders fly in, top and bottom. */
  bandTop: number;
  bandBottom: number;
  /** Text and the ticket, padded: the effect stays under AA contrast there. */
  masks: readonly Box[];
}

/** The elements the layout is measured from. */
export interface FlowAnchors {
  layer: HTMLElement;
  rail: HTMLElement;
  head: HTMLElement;
  lead: HTMLElement;
  /** The band the layer stops above (the sample tape). */
  floor: HTMLElement;
  /** Text the effect must stay light behind. */
  text: readonly HTMLElement[];
  /** Opaque panels (the sign-in ticket), masked whole. */
  panels: readonly HTMLElement[];
}

/** Every line box of the text inside `el`, as client rects. */
export function textRects(el: HTMLElement): DOMRect[] {
  const out: DOMRect[] = [];
  const doc = el.ownerDocument;
  const walker = doc.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  const range = doc.createRange();
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    if (!n.textContent?.trim()) continue;
    range.selectNodeContents(n);
    for (const r of Array.from(range.getClientRects())) out.push(r);
  }
  return out;
}

/** The pure part: rects in, line geometry out. */
export function computeLayout(input: {
  width: number;
  height: number;
  railX: number;
  railW: number;
  leadBottom: number;
  band: number;
  masks: readonly Box[];
}): FlowLayout {
  const { width, height, railX, railW, leadBottom, band } = input;
  const phone = width < 768;
  const base = leadBottom + band - (phone ? 18 : 26);
  const rise = Math.max(24, Math.min(band - 30, phone ? 78 : 118));
  const rise1 = rise * 0.36;
  const rise2 = rise * 0.5;
  const square = Math.max(10, rise * 0.15);
  const xAt = (t: number) => railX + t * railW;
  const top = xAt(T_NOW) - square;
  const points: [number, number][] = [
    [xAt(0), base],
    [xAt(T_OPEN), base],
    [xAt(T_OPEN) + Math.max(6, railW * 0.011), base - rise1],
    [xAt(dayFrac('17:15:22')), base - rise1],
    [top, base - rise1 - rise2],
  ];
  return {
    width,
    height,
    phone,
    railX,
    railW,
    base,
    rise1,
    rise2,
    square,
    points,
    bandTop: 6,
    bandBottom: Math.min(height - 4, base + 22),
    masks: input.masks.slice(0, MAX_MASKS),
  };
}

/** Measures the live page. Returns null while it has no size. */
export function measureFlow(a: FlowAnchors): FlowLayout | null {
  const pr = a.layer.getBoundingClientRect();
  if (pr.width <= 0) return null;
  const rel = (r: DOMRect, pad: number): Box => [
    r.left - pr.left - pad,
    r.top - pr.top - pad,
    r.width + pad * 2,
    r.height + pad * 2,
  ];
  const rail = a.rail.getBoundingClientRect();
  const panels = a.panels.map((p) => rel(p.getBoundingClientRect(), 0));
  const text = a.text.flatMap((el) => textRects(el).map((r) => rel(r, 6)));
  return computeLayout({
    width: pr.width,
    height: Math.max(200, a.floor.getBoundingClientRect().top - pr.top + 2),
    railX: rail.left - pr.left,
    railW: rail.width,
    leadBottom: a.lead.getBoundingClientRect().bottom - pr.top,
    band: parseFloat(getComputedStyle(a.head).paddingBottom) || 116,
    // Panels first, so they always fit under the cap.
    masks: [...panels, ...text],
  });
}

/** The still frame as SVG: the settled line, the row ticks and the rest of the day. */
export interface StillFrame {
  viewBox: string;
  line: string;
  future: { x1: number; x2: number; y: number };
  ticks: readonly { x: number; y1: number; y2: number; halt: boolean }[];
}

export function stillFrame(
  l: FlowLayout,
  rowTimes: readonly number[],
  haltIndex: number,
): StillFrame {
  const top = l.base - l.rise1 - l.rise2;
  const q = l.square;
  const pts = l.points.map(([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`).join(' L');
  const last = l.points[l.points.length - 1];
  return {
    viewBox: `0 0 ${l.width.toFixed(0)} ${l.height.toFixed(0)}`,
    line: `M${pts} h${q.toFixed(1)} v${(-q).toFixed(1)} h${(-q).toFixed(1)} V${top.toFixed(1)}`,
    future: { x1: last[0] + q + 4, x2: l.railX + T_CLOSE * l.railW, y: top },
    ticks: rowTimes.map((t, i) => ({
      x: l.railX + t * l.railW,
      y1: l.base + 9,
      y2: l.base + 15,
      halt: i === haltIndex,
    })),
  };
}
