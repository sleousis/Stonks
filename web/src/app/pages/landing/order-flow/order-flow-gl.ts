/**
 * "Order flow": the landing page's background, drawn in plain WebGL 2.
 * Fine ink and grey points drift in from the right, wait beside the rising
 * line, step onto it in cobalt and print out. The line is the sample day
 * laid on the session strip's time axis.
 *
 * Built for a fast start and cheap frames (Lighthouse and trace baseline of
 * 2026-12-07): no library (three.js was 549 kB for two draw calls), shaders
 * compiled in parallel and polled with `KHR_parallel_shader_compile`, and
 * the line drawn on a quad around its own band instead of the whole hero.
 * This core has no DOM, so it runs in a worker where the browser can (see
 * `order-flow-scene.ts`): the first WebGL context alone blocked the page's
 * main thread for 170 to 360 ms.
 *
 * Legibility is enforced here, not by convention: inside every masked text
 * box no composited pixel may be more than 7.5% ink, which keeps the
 * darkest pixel behind the headline lighter than the hairline colour
 * (#dfe2e8), where muted text still reads at 4.8:1.
 */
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

/** A colour as sRGB 0..1. */
export interface Rgb {
  x: number;
  y: number;
  z: number;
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

/** The backing store's pixel ratio and the number of orders drawn. */
export interface SceneSize {
  dpr: number;
  points: number;
}

/**
 * Size for a quality tier: phones and coarse pointers cap the pixel ratio
 * at 1.5, phones draw a smaller backing store (never under one pixel per
 * CSS pixel) and fewer orders.
 */
export function sceneSize(
  l: FlowLayout,
  tier: number,
  deviceDpr: number,
  coarse: boolean,
): SceneSize {
  const t = TIERS[Math.max(0, Math.min(MAX_TIER, Math.round(tier)))];
  const cap = Math.min(t.dpr, l.phone || coarse ? 1.5 : 2);
  const full = Math.min(deviceDpr || 1, cap);
  const dpr = l.phone ? Math.max(Math.min(1, full), full * 0.75) : full;
  return { dpr, points: Math.round((l.phone ? PHONE_POINTS : MAX_POINTS) * t.share) };
}

/** The four token colours as sRGB, as the shaders take them. */
export interface SceneRgb {
  ink: Rgb;
  grey: Rgb;
  line: Rgb;
  red: Rgb;
}

/** Parses the page's colour tokens. */
export function sceneRgb(c: SceneColors): SceneRgb {
  return {
    ink: parseColor(c.ink, [0.05, 0.07, 0.09]),
    grey: parseColor(c.grey, [0.35, 0.38, 0.43]),
    line: parseColor(c.line, [0.16, 0.24, 0.88]),
    red: parseColor(c.halt, [0.76, 0.18, 0.18]),
  };
}

/** Max ink share of a pixel inside a text box (see the file comment). */
const TEXT_CAP = 0.075;
/** `KHR_parallel_shader_compile`'s query. */
const COMPLETION_STATUS_KHR = 0x91b1;

/** Parses `#rgb`, `#rrggbb` or `rgb(r g b)` to sRGB 0..1, no colour management. */
export function parseColor(css: string, fallback: [number, number, number] = [0, 0, 0]): Rgb {
  const s = css.trim();
  const rgb = (r: number, g: number, b: number): Rgb => ({ x: r, y: g, z: b });
  let m = /^#([0-9a-f]{3})$/i.exec(s);
  if (m) {
    const [r, g, b] = m[1].split('').map((c) => parseInt(c + c, 16) / 255);
    return rgb(r, g, b);
  }
  m = /^#([0-9a-f]{6})/i.exec(s);
  if (m) {
    const n = parseInt(m[1], 16);
    return rgb(((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255);
  }
  m = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)/i.exec(s);
  if (m) return rgb(+m[1] / 255, +m[2] / 255, +m[3] / 255);
  return rgb(...fallback);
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

/** Pass 1's quad: corners in layer CSS pixels, around the line's own band. */
const LINE_VERT = /* glsl */ `#version 300 es
  in vec2 aCorner;
  uniform vec2 uRes;
  void main() { gl_Position = vec4(aCorner.x / uRes.x * 2.0 - 1.0, 1.0 - aCorner.y / uRes.y * 2.0, 0.0, 1.0); }`;

function lineFrag(rows: number): string {
  return /* glsl */ `#version 300 es
  precision highp float;
  uniform vec2 uRes; uniform float uDpr; uniform float uDay; uniform float uHalt;
  uniform float uPrint; uniform float uQ; uniform vec2 uRail; uniform vec2 uP[5];
  uniform float uTicks[${rows}]; uniform int uHaltI; uniform float uClose;
  uniform vec3 uInk; uniform vec3 uLine; uniform vec3 uRed;
  out vec4 fragColor;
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
    if (p.y >= yB + 8.0) {
      for (int i = 0; i < ${rows}; i++) {
        float tx = uRail.x + uTicks[i] * uRail.y;
        float on = step(uTicks[i] - 0.0005, uDay);
        float a = on * (1.0 - smoothstep(0.4, 1.0, abs(p.x - tx)))
          * step(yB + 9.0, p.y) * step(p.y, yB + 15.0);
        if (i == uHaltI) tkRed = max(tkRed, a); else tk = max(tk, a);
      }
    }
    vec3 c = uLine; float a = max(line, sqa) * 0.95;
    // While the halt holds, the head of the line reads red.
    float nearHead = 1.0 - smoothstep(0.0, 26.0, abs(p.x - hx));
    c = mix(c, uRed, uHalt * nearHead * line);
    vec4 o = vec4(c * a, a);
    float ia = max(fut * 0.18, tk * 0.38);
    o = o + vec4(uInk * ia, ia) * (1.0 - o.a);
    o = o + vec4(uRed * tkRed * 0.8, tkRed * 0.8) * (1.0 - o.a);
    if (o.a <= 0.0) discard;
    float ca = capAlpha(p, o.a);
    fragColor = o * (ca / o.a);
  }`;
}

// Pass 2: the orders. Each point's whole life comes from the flow clock
// and its seed, so there is no state to step and nothing to allocate.
const POINT_VERT = /* glsl */ `#version 300 es
  in vec4 aSeed;
  uniform vec2 uRes; uniform float uDpr; uniform float uFlow; uniform float uDay;
  uniform float uHalt; uniform vec2 uRail; uniform vec2 uP[5];
  uniform vec2 uPointer; uniform float uPointerOn; uniform vec2 uBand;
  out float vSettle; out float vAlpha; out float vRed; out float vGrey;
  out vec2 vPos;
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
  }`;

const POINT_FRAG = /* glsl */ `#version 300 es
  precision highp float;
  uniform vec3 uInk; uniform vec3 uGrey; uniform vec3 uLine; uniform vec3 uRed; uniform float uQuiet;
  in float vSettle; in float vAlpha; in float vRed; in float vGrey; in vec2 vPos;
  out vec4 fragColor;
  ${MASK_GLSL}
  void main() {
    vec3 c = mix(mix(uInk, uGrey, vGrey), uLine, vSettle);
    c = mix(c, uRed, vRed);
    float a = vAlpha * mix(mix(0.26, 0.4, vGrey), 0.62, vSettle) * (1.0 - uQuiet);
    a = capAlpha(vPos, a);
    fragColor = vec4(c * a, a);
  }`;

type Uniforms = Record<string, WebGLUniformLocation | null>;

interface Program {
  prog: WebGLProgram;
  shaders: WebGLShader[];
  u: Uniforms;
}

/** Called once if the GPU drops the context; the owner shows the still frame. */
export type LostHandler = () => void;

/**
 * The drawing core: two WebGL 2 programs on a canvas, on the page or in a
 * worker (an OffscreenCanvas). No DOM: the owner sizes and fades the
 * element, owns the clock and passes the size for each quality tier.
 */
export class GlScene {
  private readonly gl: WebGL2RenderingContext;
  private readonly parallel: boolean;
  private line: Program | null = null;
  private points: Program | null = null;
  private pending: { prog: WebGLProgram; shaders: WebGLShader[] }[] = [];
  private failed = '';
  private readonly lineBuf: WebGLBuffer;
  private readonly seedBuf: WebGLBuffer;
  private readonly lineVao: WebGLVertexArrayObject;
  private readonly pointVao: WebGLVertexArrayObject;
  private layout: FlowLayout | null = null;
  private size: SceneSize = { dpr: 1, points: MAX_POINTS };
  private disposed = false;
  private colors: SceneRgb;
  private readonly onLost = (e: Event) => {
    e.preventDefault();
    this.lost?.();
  };

  constructor(
    private readonly canvas: HTMLCanvasElement | OffscreenCanvas,
    private readonly rowTimes: readonly number[],
    private readonly haltIndex: number,
    colors: SceneRgb,
    private readonly lost?: LostHandler,
  ) {
    const gl = canvas.getContext('webgl2', {
      alpha: true,
      premultipliedAlpha: true,
      antialias: false,
      depth: false,
      stencil: false,
      powerPreference: 'low-power',
      preserveDrawingBuffer: false,
    }) as WebGL2RenderingContext | null;
    if (!gl) throw new Error('no WebGL 2');
    this.gl = gl;
    this.parallel = !!gl.getExtension('KHR_parallel_shader_compile');
    canvas.addEventListener('webglcontextlost', this.onLost as EventListener);
    this.colors = colors;

    // Both programs compile in the background; `ready()` polls them.
    this.pending = [
      this.compile(LINE_VERT, lineFrag(rowTimes.length)),
      this.compile(POINT_VERT, POINT_FRAG),
    ];

    this.lineVao = gl.createVertexArray()!;
    this.lineBuf = gl.createBuffer()!;
    this.pointVao = gl.createVertexArray()!;
    this.seedBuf = gl.createBuffer()!;
    // Each order's whole life comes from the flow clock and its seed.
    const seeds = new Float32Array(MAX_POINTS * 4);
    let s = 1234567;
    for (let i = 0; i < seeds.length; i++) {
      s = (s * 1664525 + 1013904223) >>> 0;
      seeds[i] = s / 4294967296;
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, this.seedBuf);
    gl.bufferData(gl.ARRAY_BUFFER, seeds, gl.STATIC_DRAW);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.lineBuf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(12), gl.DYNAMIC_DRAW);
    gl.bindBuffer(gl.ARRAY_BUFFER, null);
    gl.disable(gl.DEPTH_TEST);
    gl.clearColor(0, 0, 0, 0);
  }

  /**
   * True once both programs are linked. Never blocks where the browser
   * compiles in parallel; elsewhere the first call waits for the link.
   * Throws when a program fails, so the caller keeps the still frame.
   */
  ready(): boolean {
    if (this.failed) throw new Error(this.failed);
    if (this.line && this.points) return true;
    if (this.disposed) return false;
    const gl = this.gl;
    if (
      this.parallel &&
      this.pending.some((p) => !gl.getProgramParameter(p.prog, COMPLETION_STATUS_KHR))
    ) {
      return false;
    }
    const [line, points] = this.pending.map((p) => this.finish(p));
    this.pending = [];
    if (!line || !points) {
      this.failed ||= 'shader link failed';
      throw new Error(this.failed);
    }
    this.line = line;
    this.points = points;
    this.bindAttributes();
    this.applyColors();
    if (this.layout) this.applyLayout();
    return true;
  }

  setColors(c: SceneRgb): void {
    this.colors = c;
    this.applyColors();
  }

  /** New geometry, or a new quality tier's size. */
  setLayout(l: FlowLayout, size: SceneSize): void {
    if (this.disposed) return;
    this.layout = l;
    this.size = size;
    this.canvas.width = Math.max(1, Math.floor(l.width * size.dpr));
    this.canvas.height = Math.max(1, Math.floor(l.height * size.dpr));
    this.applyLayout();
  }

  /** Draws one frame: a few uniforms and two draw calls. */
  render(f: SceneFrame): void {
    if (!this.layout || !this.line || !this.points || this.disposed) return;
    const gl = this.gl;
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND);

    // Pass 1: the rising line on the session axis, the row ticks under it
    // and the dotted rest of the day, premultiplied "over".
    let u = this.line.u;
    gl.useProgram(this.line.prog);
    gl.uniform1f(u['uDay'], f.day);
    gl.uniform1f(u['uHalt'], f.halt);
    gl.uniform1f(u['uPrint'], f.print);
    gl.blendEquation(gl.FUNC_ADD);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.bindVertexArray(this.lineVao);
    gl.drawArrays(gl.TRIANGLES, 0, 6);

    // Pass 2: max blending, so overlapping orders never stack darker than
    // one order and the per-fragment cap bounds the composited pixel.
    u = this.points.u;
    gl.useProgram(this.points.prog);
    gl.uniform1f(u['uDay'], f.day);
    gl.uniform1f(u['uHalt'], f.halt);
    gl.uniform1f(u['uFlow'], f.flow);
    gl.uniform1f(u['uQuiet'], f.quiet);
    gl.uniform2f(u['uPointer'], f.pointerX, f.pointerY);
    gl.uniform1f(u['uPointerOn'], f.pointerOn);
    gl.blendEquation(gl.MAX);
    gl.blendFunc(gl.ONE, gl.ONE);
    gl.bindVertexArray(this.pointVao);
    if (f.quiet < 1) gl.drawArrays(gl.POINTS, 0, this.size.points);
    gl.bindVertexArray(null);
  }

  /**
   * Test hook: the darkest composited pixel behind each box, over `ground`
   * (sRGB 0..255), as a luminance. Call right after `render`.
   */
  probe(
    boxes: Record<string, readonly Box[]>,
    ground: readonly [number, number, number],
  ): Record<string, { lum: number; x: number; y: number }> {
    const g = this.gl;
    const dpr = this.size.dpr;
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
    const gl = this.gl;
    this.canvas.removeEventListener('webglcontextlost', this.onLost as EventListener);
    for (const p of [this.line, this.points, ...this.pending]) {
      if (!p) continue;
      p.shaders.forEach((s) => gl.deleteShader(s));
      gl.deleteProgram(p.prog);
    }
    gl.deleteBuffer(this.lineBuf);
    gl.deleteBuffer(this.seedBuf);
    gl.deleteVertexArray(this.lineVao);
    gl.deleteVertexArray(this.pointVao);
    gl.getExtension('WEBGL_lose_context')?.loseContext();
  }

  // -------------------------------------------------------------------------

  private compile(vs: string, fs: string): { prog: WebGLProgram; shaders: WebGLShader[] } {
    const gl = this.gl;
    const prog = gl.createProgram()!;
    const shaders = [
      [gl.VERTEX_SHADER, vs],
      [gl.FRAGMENT_SHADER, fs],
    ].map(([type, src]) => {
      const sh = gl.createShader(type as number)!;
      gl.shaderSource(sh, src as string);
      gl.compileShader(sh);
      gl.attachShader(prog, sh);
      return sh;
    });
    gl.linkProgram(prog);
    return { prog, shaders };
  }

  /** Checks a linked program and reads its uniform locations; null when it failed. */
  private finish(p: { prog: WebGLProgram; shaders: WebGLShader[] }): Program | null {
    const gl = this.gl;
    if (!gl.getProgramParameter(p.prog, gl.LINK_STATUS)) {
      // i18n-ok: kept for inspect().why. The still frame needs no alarm.
      this.failed = `shader link failed: ${gl.getProgramInfoLog(p.prog) ?? ''}`.trim();
      return null;
    }
    const u: Uniforms = {};
    const n = gl.getProgramParameter(p.prog, gl.ACTIVE_UNIFORMS) as number;
    for (let i = 0; i < n; i++) {
      const info = gl.getActiveUniform(p.prog, i);
      if (!info) continue;
      const name = info.name.replace(/\[0\]$/, '');
      u[name] = gl.getUniformLocation(p.prog, name);
    }
    return { ...p, u };
  }

  private bindAttributes(): void {
    const gl = this.gl;
    const corner = gl.getAttribLocation(this.line!.prog, 'aCorner');
    gl.bindVertexArray(this.lineVao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.lineBuf);
    gl.enableVertexAttribArray(corner);
    gl.vertexAttribPointer(corner, 2, gl.FLOAT, false, 0, 0);
    const seed = gl.getAttribLocation(this.points!.prog, 'aSeed');
    gl.bindVertexArray(this.pointVao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.seedBuf);
    gl.enableVertexAttribArray(seed);
    gl.vertexAttribPointer(seed, 4, gl.FLOAT, false, 0, 0);
    gl.bindVertexArray(null);
    gl.bindBuffer(gl.ARRAY_BUFFER, null);
  }

  private applyColors(): void {
    if (!this.line || !this.points) return;
    const gl = this.gl;
    const { ink, grey, line, red } = this.colors;
    for (const p of [this.line, this.points]) {
      gl.useProgram(p.prog);
      gl.uniform3f(p.u['uInk'], ink.x, ink.y, ink.z);
      gl.uniform3f(p.u['uGrey'], grey.x, grey.y, grey.z);
      gl.uniform3f(p.u['uLine'], line.x, line.y, line.z);
      gl.uniform3f(p.u['uRed'], red.x, red.y, red.z);
    }
  }

  /** The uniforms that change only with the layout, and the line pass's quad. */
  private applyLayout(): void {
    const l = this.layout;
    if (!l || !this.line || !this.points || this.disposed) return;
    const gl = this.gl;
    const pts = new Float32Array(10);
    l.points.forEach(([x, y], i) => pts.set([x, y], i * 2));
    const masks = new Float32Array(MAX_MASKS * 4);
    for (let i = 0; i < MAX_MASKS; i++) {
      const m: Box | undefined = l.masks[i];
      masks.set(m ? [m[0], m[1], m[2], m[3]] : [-1e4, -1e4, 0, 0], i * 4);
    }
    for (const p of [this.line, this.points]) {
      const u = p.u;
      gl.useProgram(p.prog);
      gl.uniform2f(u['uRes'], l.width, l.height);
      gl.uniform1f(u['uDpr'], this.size.dpr);
      gl.uniform2f(u['uRail'], l.railX, l.railW);
      gl.uniform2fv(u['uP'], pts);
      gl.uniform4fv(u['uMask'], masks);
      gl.uniform1i(u['uMaskN'], Math.min(MAX_MASKS, l.masks.length));
    }
    const u = this.line.u;
    gl.useProgram(this.line.prog);
    gl.uniform1f(u['uQ'], l.square);
    gl.uniform1fv(u['uTicks'], new Float32Array(this.rowTimes));
    gl.uniform1i(u['uHaltI'], this.haltIndex);
    gl.uniform1f(u['uClose'], T_CLOSE);
    gl.useProgram(this.points.prog);
    gl.uniform2f(this.points.u['uBand'], l.bandTop, l.bandBottom);
    // The line, its square, the dotted rest of the day and the ticks all sit
    // in this band: the line pass shades it alone, not the whole hero.
    const [x0, x1] = [l.railX - 4, l.railX + T_CLOSE * l.railW + 4];
    const top = l.base - l.rise1 - l.rise2 - l.square - 6;
    const [y0, y1] = [Math.max(0, top), Math.min(l.height, l.base + 18)];
    gl.bindBuffer(gl.ARRAY_BUFFER, this.lineBuf);
    gl.bufferSubData(
      gl.ARRAY_BUFFER,
      0,
      new Float32Array([x0, y0, x1, y0, x0, y1, x0, y1, x1, y0, x1, y1]),
    );
    gl.bindBuffer(gl.ARRAY_BUFFER, null);
  }
}
