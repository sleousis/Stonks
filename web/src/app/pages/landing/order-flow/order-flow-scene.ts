/**
 * "Order flow": the landing page's background, in three.js. Fine ink and
 * grey points drift in from the right, wait beside the rising line, step
 * onto it in cobalt and print out. The line is the sample day laid on the
 * session strip's time axis. Loaded with a dynamic import on /landing only;
 * three never leaves this module. The caller owns the clock and calls
 * `render` with the state of each frame.
 *
 * Legibility is enforced here, not by convention: inside every masked text
 * box no composited pixel may be more than 7.5% ink, which keeps the
 * darkest pixel behind the headline lighter than the hairline colour
 * (#dfe2e8), where muted text still reads at 4.8:1.
 */
import {
  BufferAttribute,
  BufferGeometry,
  CustomBlending,
  MaxEquation,
  Mesh,
  NormalBlending,
  OneFactor,
  OrthographicCamera,
  PlaneGeometry,
  Points,
  Scene,
  ShaderMaterial,
  Vector2,
  Vector3,
  Vector4,
  WebGLRenderer,
} from 'three';

import { type Box, type FlowLayout, MAX_MASKS } from './layout';
import { T_CLOSE } from './replay';

/** Colours as CSS strings, read from the page's tokens. */
export interface SceneColors {
  ink: string;
  grey: string;
  line: string;
  halt: string;
}

/** One frame's state, set by the caller's clock. */
export interface SceneFrame {
  /** Session fraction where Now stands. */
  day: number;
  /** 0..1 while the halt holds. */
  halt: number;
  /** 0..1 of the square last print. */
  print: number;
  /** The flow clock in seconds (held during the halt). */
  flow: number;
  /** 0..1: 1 shows the line alone (reduced motion, or slow frames gave up). */
  quiet: number;
  /** The eased pointer, in layer CSS pixels, and how much it holds the flow. */
  pointerX: number;
  pointerY: number;
  pointerOn: number;
}

export interface SceneOptions {
  rowTimes: readonly number[];
  haltIndex: number;
  colors: SceneColors;
  /** Called once if the GPU drops the context; the caller shows the still frame. */
  onLost?: () => void;
}

/** Quality tiers, worst last: device pixel ratio cap and point share. */
const TIERS = [
  { dpr: 2, share: 1 },
  { dpr: 1.5, share: 1 },
  { dpr: 1, share: 1 },
  { dpr: 1, share: 2 / 3 },
] as const;
export const MAX_TIER = TIERS.length - 1;

const MAX_POINTS = 2000;
const PHONE_POINTS = 420;
/** Max ink share of a pixel inside a text box (see the file comment). */
const TEXT_CAP = 0.075;

/** Parses `#rgb`, `#rrggbb` or `rgb(r g b)` to sRGB 0..1, no colour management. */
export function parseColor(css: string, fallback: [number, number, number] = [0, 0, 0]): Vector3 {
  const s = css.trim();
  let m = /^#([0-9a-f]{3})$/i.exec(s);
  if (m) {
    const [r, g, b] = m[1].split('').map((c) => parseInt(c + c, 16) / 255);
    return new Vector3(r, g, b);
  }
  m = /^#([0-9a-f]{6})/i.exec(s);
  if (m) {
    const n = parseInt(m[1], 16);
    return new Vector3(((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255);
  }
  m = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)/i.exec(s);
  if (m) return new Vector3(+m[1] / 255, +m[2] / 255, +m[3] / 255);
  return new Vector3(...fallback);
}

/** True when this browser can draw the scene (three needs WebGL 2). */
export function webglSupported(doc: Document = document): boolean {
  try {
    const c = doc.createElement('canvas');
    return !!c.getContext('webgl2');
  } catch {
    return false;
  }
}

const MASK_GLSL = /* glsl */ `
  uniform vec4 uMask[${MAX_MASKS}];
  uniform int uMaskN;
  float rboxD(vec2 p, vec4 r) {
    vec2 c = r.xy + r.zw * 0.5;
    vec2 d = abs(p - c) - r.zw * 0.5;
    return length(max(d, 0.0)) + min(max(d.x, d.y), 0.0);
  }
  float textMask(vec2 p) {
    float m = 0.0;
    for (int i = 0; i < ${MAX_MASKS}; i++) {
      if (i >= uMaskN) break;
      m = max(m, 1.0 - smoothstep(0.0, 14.0, rboxD(p, uMask[i])));
    }
    return m;
  }
  float capAlpha(vec2 p, float a) { return min(a, mix(1.0, ${TEXT_CAP.toFixed(3)}, textMask(p))); }
`;

export class OrderFlowScene {
  readonly canvas: HTMLCanvasElement;
  private readonly renderer: WebGLRenderer;
  private readonly scene = new Scene();
  private readonly camera = new OrthographicCamera(-1, 1, 1, -1, 0, 1);
  private readonly lineGeo = new PlaneGeometry(2, 2);
  private readonly pointGeo = new BufferGeometry();
  private readonly lineMat: ShaderMaterial;
  private readonly pointMat: ShaderMaterial;
  private readonly u;
  private layout: FlowLayout | null = null;
  private tier = 0;
  private reduced = false;
  private running = false;
  private disposed = false;
  private count = MAX_POINTS;
  private readonly onLost = (e: Event) => {
    e.preventDefault();
    this.running = false;
    this.options.onLost?.();
  };

  constructor(
    private readonly host: HTMLElement,
    private readonly options: SceneOptions,
  ) {
    const rows = options.rowTimes.length;
    this.renderer = new WebGLRenderer({
      alpha: true,
      premultipliedAlpha: true,
      antialias: false,
      depth: false,
      stencil: false,
      powerPreference: 'low-power',
      preserveDrawingBuffer: false,
    });
    this.renderer.setClearColor(0x000000, 0);
    this.canvas = this.renderer.domElement;
    this.canvas.setAttribute('aria-hidden', 'true');
    // Styled here: the canvas is made by script, outside the page's scoped styles.
    Object.assign(this.canvas.style, {
      position: 'absolute',
      inset: '0',
      width: '100%',
      height: '100%',
      opacity: '0',
      transition: 'opacity 600ms cubic-bezier(0.16, 1, 0.3, 1)',
    });
    this.canvas.addEventListener('webglcontextlost', this.onLost);

    this.u = {
      uRes: { value: new Vector2(1, 1) },
      uDpr: { value: 1 },
      uFlow: { value: 0 },
      uDay: { value: 0 },
      uHalt: { value: 0 },
      uPrint: { value: 0 },
      uQuiet: { value: 0 },
      uRail: { value: new Vector2() },
      uQ: { value: 10 },
      uP: { value: Array.from({ length: 5 }, () => new Vector2()) },
      uPointer: { value: new Vector2(-9999, -9999) },
      uPointerOn: { value: 0 },
      uBand: { value: new Vector2() },
      uMask: { value: Array.from({ length: MAX_MASKS }, () => new Vector4(-1e4, -1e4, 0, 0)) },
      uMaskN: { value: 0 },
      uTicks: { value: [...options.rowTimes] },
      uHaltI: { value: options.haltIndex },
      uClose: { value: T_CLOSE },
      uInk: { value: new Vector3() },
      uGrey: { value: new Vector3() },
      uLine: { value: new Vector3() },
      uRed: { value: new Vector3() },
    };
    this.setColors(options.colors);

    // Pass 1: the rising line on the session axis, the row ticks under it
    // and the dotted rest of the day. One full-screen fragment pass.
    this.lineMat = new ShaderMaterial({
      uniforms: this.u,
      transparent: true,
      depthTest: false,
      depthWrite: false,
      premultipliedAlpha: true,
      blending: NormalBlending,
      vertexShader: /* glsl */ `void main() { gl_Position = vec4(position.xy, 0.0, 1.0); }`,
      fragmentShader: /* glsl */ `
        precision highp float;
        uniform vec2 uRes; uniform float uDpr; uniform float uDay; uniform float uHalt;
        uniform float uPrint; uniform float uQ; uniform vec2 uRail; uniform vec2 uP[5];
        uniform float uTicks[${rows}]; uniform int uHaltI; uniform float uClose;
        uniform vec3 uInk; uniform vec3 uLine; uniform vec3 uRed;
        ${MASK_GLSL}
        float segD(vec2 p, vec2 a, vec2 b) {
          vec2 pa = p - a, ba = b - a;
          float h = clamp(dot(pa, ba) / max(dot(ba, ba), 1e-4), 0.0, 1.0);
          return length(pa - ba * h);
        }
        // A segment cut at the replay head.
        float segClip(vec2 p, vec2 a, vec2 b, float hx) {
          if (hx <= a.x) return 1e4;
          if (hx < b.x) b = mix(a, b, (hx - a.x) / max(b.x - a.x, 1e-4));
          return segD(p, a, b);
        }
        void main() {
          vec2 p = vec2(gl_FragCoord.x, uRes.y * uDpr - gl_FragCoord.y) / uDpr;
          float hx = uRail.x + uDay * uRail.y;
          float d = 1e4;
          for (int i = 0; i < 4; i++) d = min(d, segClip(p, uP[i], uP[i + 1], hx));
          // The square last print, settling 1 px as it lands.
          vec2 s0 = uP[4] + vec2(0.0, 1.0 - uPrint);
          vec2 s1 = s0 + vec2(uQ, 0.0), s2 = s0 + vec2(uQ, -uQ), s3 = s0 + vec2(0.0, -uQ);
          float sq = min(min(segD(p, s0, s1), segD(p, s1, s2)), min(segD(p, s2, s3), segD(p, s3, s0)));
          float w = 0.8;
          float aw = fwidth(p.x) * 0.75;
          float line = 1.0 - smoothstep(w - aw, w + aw, d);
          // The square and the rest of the day show only while the head is at Now.
          float atNow = uPrint * step(uP[4].x + uQ - 1.0, hx);
          float sqa = (1.0 - smoothstep(w - aw, w + aw, sq)) * atNow;
          // The rest of the day after Now: a dotted hairline to the close.
          float yTop = uP[4].y; float xs = uP[4].x + uQ; float xe = uRail.x + uClose * uRail.y;
          float fut = (1.0 - smoothstep(0.35, 0.9, abs(p.y - yTop))) * step(xs + 4.0, p.x)
            * step(p.x, xe) * step(mod(p.x - xs, 7.0), 1.6) * atNow;
          // A tick under the base for each printed row; the halt's in red.
          float tk = 0.0; float tkRed = 0.0; float yB = uP[0].y;
          for (int i = 0; i < ${rows}; i++) {
            float tx = uRail.x + uTicks[i] * uRail.y;
            float on = step(uTicks[i] - 0.0005, uDay);
            float a = on * (1.0 - smoothstep(0.4, 1.0, abs(p.x - tx)))
              * step(yB + 9.0, p.y) * step(p.y, yB + 15.0);
            if (i == uHaltI) tkRed = max(tkRed, a); else tk = max(tk, a);
          }
          vec3 c = uLine; float a = max(line, sqa) * 0.95;
          // While the halt holds, the head of the line reads red.
          float nearHead = 1.0 - smoothstep(0.0, 26.0, abs(p.x - hx));
          c = mix(c, uRed, uHalt * nearHead * line);
          vec4 o = vec4(c * a, a);
          float ia = max(fut * 0.18, tk * 0.38);
          o = o + vec4(uInk * ia, ia) * (1.0 - o.a);
          o = o + vec4(uRed * tkRed * 0.8, tkRed * 0.8) * (1.0 - o.a);
          float ca = capAlpha(p, o.a);
          gl_FragColor = o * (o.a > 0.0 ? ca / o.a : 0.0);
        }`,
    });
    const quad = new Mesh(this.lineGeo, this.lineMat);
    quad.frustumCulled = false;
    this.scene.add(quad);

    // Pass 2: the orders. Each point's whole life comes from the flow clock
    // and its seed, so there is no state to step and nothing to allocate.
    const seeds = new Float32Array(MAX_POINTS * 4);
    let s = 1234567;
    for (let i = 0; i < seeds.length; i++) {
      s = (s * 1664525 + 1013904223) >>> 0;
      seeds[i] = s / 4294967296;
    }
    this.pointGeo.setAttribute(
      'position',
      new BufferAttribute(new Float32Array(MAX_POINTS * 3), 3),
    );
    this.pointGeo.setAttribute('aSeed', new BufferAttribute(seeds, 4));
    this.pointMat = new ShaderMaterial({
      uniforms: this.u,
      transparent: true,
      depthTest: false,
      depthWrite: false,
      // Max blending: overlapping orders never stack darker than one order,
      // so the per-fragment cap bounds the composited pixel.
      blending: CustomBlending,
      blendEquation: MaxEquation,
      blendSrc: OneFactor,
      blendDst: OneFactor,
      blendEquationAlpha: MaxEquation,
      blendSrcAlpha: OneFactor,
      blendDstAlpha: OneFactor,
      vertexShader: /* glsl */ `
        attribute vec4 aSeed;
        uniform vec2 uRes; uniform float uDpr; uniform float uFlow; uniform float uDay;
        uniform float uHalt; uniform vec2 uRail; uniform vec2 uP[5];
        uniform vec2 uPointer; uniform float uPointerOn; uniform vec2 uBand;
        varying float vSettle; varying float vAlpha; varying float vRed; varying float vGrey;
        varying vec2 vPos;
        float lineY(float x) {
          if (x <= uP[1].x) return uP[0].y;
          if (x <= uP[2].x) return mix(uP[1].y, uP[2].y, (x - uP[1].x) / max(uP[2].x - uP[1].x, 1.0));
          if (x <= uP[3].x) return uP[2].y;
          if (x <= uP[4].x) return mix(uP[3].y, uP[4].y, (x - uP[3].x) / max(uP[4].x - uP[3].x, 1.0));
          return uP[4].y;
        }
        float stepE(float t) { t = clamp(t, 0.0, 1.0); return t * t * (3.0 - 2.0 * t); }
        void main() {
          float life = 11.0 + aSeed.x * 7.0;
          float ph = fract(uFlow / life + aSeed.y);
          // Where this order settles: on the drawn line, weighted to the head.
          float hx = uRail.x + uDay * uRail.y;
          float tx = mix(uP[0].x, hx, 1.0 - aSeed.z * aSeed.z);
          vec2 target = vec2(tx, lineY(tx));
          vec2 start = vec2(uRes.x + 6.0 + aSeed.w * 60.0,
            mix(uBand.x, uBand.y, fract(aSeed.x * 7.13 + aSeed.w * 3.71)));
          // Travel, wait beside the line, step onto it, sit, print out.
          float s = clamp(ph / 0.62, 0.0, 1.0);
          float ex = 1.0 - pow(1.0 - s, 2.4);
          // Orders ride price lanes 8 px apart and change lane in steps.
          float lane = 8.0;
          vec2 wait = target + vec2(12.0 + aSeed.y * 26.0, -lane * (1.0 + floor(aSeed.z * 4.0)));
          float lf = mix(start.y / lane, wait.y / lane, smoothstep(0.05, 0.95, s));
          float ly = floor(lf) + smoothstep(0.78, 1.0, fract(lf));
          vec2 p = vec2(mix(start.x, wait.x, ex), ly * lane);
          float snap = stepE((ph - 0.70) / 0.02);
          p = mix(p, target, snap);
          // The pointer is a hold: orders in flight queue on its right edge.
          vec2 dlt = p - uPointer; float R = 100.0;
          float hold = uPointerOn * (1.0 - step(0.62, ph)) * (1.0 - smoothstep(R * 0.7, R * 1.15, length(dlt)));
          p.x = mix(p.x, max(p.x, uPointer.x + sqrt(max(R * R - dlt.y * dlt.y, 0.0))), hold);
          vSettle = snap;
          vAlpha = smoothstep(0.0, 0.05, ph) * (1.0 - smoothstep(0.985, 0.995, ph));
          vRed = uHalt * (1.0 - smoothstep(40.0, 110.0, length(p - vec2(hx, lineY(hx))))) * (1.0 - snap);
          vGrey = step(0.55, fract(aSeed.w * 13.7));
          vPos = p;
          gl_PointSize = 2.0 * uDpr;
          gl_Position = vec4(p.x / uRes.x * 2.0 - 1.0, 1.0 - p.y / uRes.y * 2.0, 0.0, 1.0);
        }`,
      fragmentShader: /* glsl */ `
        precision highp float;
        uniform vec3 uInk; uniform vec3 uGrey; uniform vec3 uLine; uniform vec3 uRed; uniform float uQuiet;
        varying float vSettle; varying float vAlpha; varying float vRed; varying float vGrey; varying vec2 vPos;
        ${MASK_GLSL}
        void main() {
          vec3 c = mix(mix(uInk, uGrey, vGrey), uLine, vSettle);
          c = mix(c, uRed, vRed);
          float a = vAlpha * mix(mix(0.26, 0.4, vGrey), 0.62, vSettle) * (1.0 - uQuiet);
          a = capAlpha(vPos, a);
          gl_FragColor = vec4(c * a, a);
        }`,
    });
    const points = new Points(this.pointGeo, this.pointMat);
    points.frustumCulled = false;
    this.scene.add(points);
    this.host.appendChild(this.canvas);
  }

  /** Repaints with new token colours (theme change). */
  setColors(c: SceneColors): void {
    this.u.uInk.value.copy(parseColor(c.ink, [0.05, 0.07, 0.09]));
    this.u.uGrey.value.copy(parseColor(c.grey, [0.35, 0.38, 0.43]));
    this.u.uLine.value.copy(parseColor(c.line, [0.16, 0.24, 0.88]));
    this.u.uRed.value.copy(parseColor(c.halt, [0.76, 0.18, 0.18]));
  }

  /** New geometry from the page (resize, font swap). */
  setLayout(l: FlowLayout): void {
    this.layout = l;
    const u = this.u;
    u.uRes.value.set(l.width, l.height);
    u.uRail.value.set(l.railX, l.railW);
    u.uQ.value = l.square;
    l.points.forEach(([x, y], i) => u.uP.value[i].set(x, y));
    u.uBand.value.set(l.bandTop, l.bandBottom);
    u.uMaskN.value = l.masks.length;
    u.uMask.value.forEach((v, i) => {
      const m: Box | undefined = l.masks[i];
      if (m) v.set(m[0], m[1], m[2], m[3]);
      else v.set(-1e4, -1e4, 0, 0);
    });
    this.applySize();
  }

  /** 0 is full quality; each step lowers the pixel ratio, then the point count. */
  setQuality(tier: number): void {
    this.tier = Math.max(0, Math.min(MAX_TIER, Math.round(tier)));
    this.applySize();
  }

  /** Under reduced motion the pointer has no effect and only still frames are drawn. */
  setReducedMotion(reduced: boolean): void {
    this.reduced = reduced;
    this.canvas.style.transition = reduced ? 'none' : 'opacity 600ms cubic-bezier(0.16, 1, 0.3, 1)';
  }

  /** Fades the canvas in over the still frame, once a frame exists. */
  show(): void {
    this.canvas.style.opacity = '1';
  }

  /** Accept frames. The canvas is shown by the caller once the first one exists. */
  start(): void {
    if (!this.disposed) this.running = true;
  }

  /** Ignore frames until started again. */
  stop(): void {
    this.running = false;
  }

  get isRunning(): boolean {
    return this.running;
  }

  /** Draws one frame. Cheap: sets uniforms and issues two draw calls. */
  render(f: SceneFrame): void {
    if (!this.running || !this.layout) return;
    const u = this.u;
    u.uDay.value = f.day;
    u.uHalt.value = f.halt;
    u.uPrint.value = f.print;
    u.uFlow.value = f.flow;
    u.uQuiet.value = f.quiet;
    u.uPointer.value.set(f.pointerX, f.pointerY);
    u.uPointerOn.value = this.reduced ? 0 : f.pointerOn;
    this.renderer.render(this.scene, this.camera);
  }

  stats(): { tier: number; dpr: number; points: number } {
    return { tier: this.tier, dpr: this.renderer.getPixelRatio(), points: this.count };
  }

  /**
   * Test hook: the darkest composited pixel behind each box, over `ground`
   * (sRGB 0..255), as a luminance. Call right after `render`.
   */
  probe(
    boxes: Record<string, readonly Box[]>,
    ground: readonly [number, number, number],
  ): Record<string, { lum: number; x: number; y: number }> {
    const g = this.renderer.getContext();
    const dpr = this.renderer.getPixelRatio();
    const H = this.canvas.height;
    const lin = (v: number) => {
      const c = v / 255;
      return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    };
    const out: Record<string, { lum: number; x: number; y: number }> = {};
    for (const [name, rects] of Object.entries(boxes)) {
      let min = 1;
      let at: [number, number] = [-1, -1];
      for (const [bx, by, bw, bh] of rects) {
        const x = Math.max(0, Math.floor(bx * dpr));
        const y = Math.max(0, Math.floor(by * dpr));
        const w = Math.min(this.canvas.width - x, Math.floor(bw * dpr));
        const h = Math.min(H - y, Math.floor(bh * dpr));
        if (w <= 0 || h <= 0) continue;
        const buf = new Uint8Array(w * h * 4);
        g.readPixels(x, H - y - h, w, h, g.RGBA, g.UNSIGNED_BYTE, buf);
        for (let i = 0; i < buf.length; i += 4) {
          const a = buf[i + 3] / 255;
          const [r, gg, b] = [0, 1, 2].map((k) => buf[i + k] + ground[k] * (1 - a));
          const l = 0.2126 * lin(r) + 0.7152 * lin(gg) + 0.0722 * lin(b);
          if (l < min) {
            min = l;
            const px = (i / 4) % w;
            const py = h - 1 - Math.floor(i / 4 / w);
            at = [(x + px) / dpr, (y + py) / dpr];
          }
        }
      }
      out[name] = { lum: min, x: at[0], y: at[1] };
    }
    return out;
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.running = false;
    this.canvas.removeEventListener('webglcontextlost', this.onLost);
    this.lineGeo.dispose();
    this.pointGeo.dispose();
    this.lineMat.dispose();
    this.pointMat.dispose();
    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.canvas.remove();
  }

  private applySize(): void {
    const l = this.layout;
    if (!l || this.disposed) return;
    const t = TIERS[this.tier];
    const coarse = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
    const cap = Math.min(t.dpr, l.phone || coarse ? 1.5 : 2);
    // Phones draw a smaller backing store, never under one pixel per CSS pixel.
    const full = Math.min(window.devicePixelRatio || 1, cap);
    const dpr = l.phone ? Math.max(Math.min(1, full), full * 0.75) : full;
    this.renderer.setPixelRatio(dpr);
    this.renderer.setSize(l.width, l.height, false);
    this.u.uDpr.value = dpr;
    this.count = Math.round((l.phone ? PHONE_POINTS : MAX_POINTS) * t.share);
    this.pointGeo.setDrawRange(0, this.count);
  }
}
