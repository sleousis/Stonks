/**
 * The Order flow scene as the page sees it: one canvas behind the hero,
 * drawn by the WebGL 2 core in `order-flow-gl.ts`. Where the browser can
 * hand a canvas to a worker (`transferControlToOffscreen`), the core runs
 * in `order-flow.worker.ts`, so creating the WebGL context (170 to 360 ms
 * on the main thread in the 2026-12-07 trace) and linking the shaders
 * never block the replay or the sign-in form. Elsewhere it runs here, with
 * the same parallel shader compile. Loaded with a dynamic import on
 * /landing only. The caller owns the clock and calls `render` each frame.
 */
import type { Box, FlowLayout } from './layout';
import {
  GlScene,
  MAX_TIER,
  type SceneColors,
  type SceneFrame,
  type SceneSize,
  parseColor,
  sceneRgb,
  sceneSize,
} from './order-flow-gl';
import type { SceneMessage, WorkerReply } from './order-flow-protocol';

export { MAX_TIER, parseColor, sceneSize };
export type { SceneColors, SceneFrame };

export interface SceneOptions {
  rowTimes: readonly number[];
  haltIndex: number;
  colors: SceneColors;
  /** Called once if the GPU drops the context; the caller shows the still frame. */
  onLost?: () => void;
  /** Off in tests and where workers are blocked: draw on the main thread. */
  worker?: boolean;
}

const FADE = 'opacity 320ms cubic-bezier(0.16, 1, 0.3, 1)';

/** True where the scene can run in a worker. */
function canOffload(canvas: HTMLCanvasElement): boolean {
  return (
    typeof Worker === 'function' &&
    typeof OffscreenCanvas === 'function' &&
    typeof canvas.transferControlToOffscreen === 'function'
  );
}

export class OrderFlowScene {
  readonly canvas: HTMLCanvasElement;
  /** The core on this thread, or null when a worker draws. */
  private gl: GlScene | null = null;
  private worker: Worker | null = null;
  private workerState: 'linking' | 'ready' | 'failed' = 'linking';
  private workerWhy = '';
  /** A frame the worker has not drawn yet, and the one waiting behind it. */
  private inFlight = false;
  private queued: SceneFrame | null = null;
  private skipped = 0;
  private sent = 0;
  private layout: FlowLayout | null = null;
  private tier = 0;
  private size: SceneSize = { dpr: 1, points: 0 };
  private reduced = false;
  private running = false;
  private disposed = false;

  constructor(
    private readonly host: HTMLElement,
    private readonly options: SceneOptions,
  ) {
    const canvas = host.ownerDocument.createElement('canvas');
    this.canvas = canvas;
    const colors = sceneRgb(options.colors);
    const lost = () => {
      this.running = false;
      options.onLost?.();
    };
    if (options.worker !== false && canOffload(canvas)) {
      const offscreen = canvas.transferControlToOffscreen();
      this.worker = new Worker(new URL('./order-flow.worker', import.meta.url), {
        type: 'module',
      });
      this.worker.onmessage = ({ data }: MessageEvent<WorkerReply>) => this.onReply(data, lost);
      this.worker.onerror = () => this.onReply({ t: 'failed', why: 'worker failed' }, lost);
      this.post(
        {
          t: 'init',
          canvas: offscreen,
          rows: options.rowTimes,
          halt: options.haltIndex,
          colors,
        },
        [offscreen],
      );
    } else {
      this.gl = new GlScene(canvas, options.rowTimes, options.haltIndex, colors, lost);
    }
    canvas.setAttribute('aria-hidden', 'true');
    // Styled here: the canvas is made by script, outside the page's scoped styles.
    Object.assign(canvas.style, {
      position: 'absolute',
      inset: '0',
      width: '100%',
      height: '100%',
      opacity: '0',
      transition: FADE,
    });
    host.appendChild(canvas);
  }

  /** True once the programs are linked; throws when they cannot be. Never blocks. */
  ready(): boolean {
    if (this.gl) return this.gl.ready();
    if (this.workerState === 'failed') throw new Error(this.workerWhy);
    return this.workerState === 'ready';
  }

  /** Repaints with new token colours (theme change). */
  setColors(c: SceneColors): void {
    const colors = sceneRgb(c);
    if (this.gl) this.gl.setColors(colors);
    else this.post({ t: 'colors', colors });
  }

  /** New geometry from the page (resize, font swap). */
  setLayout(l: FlowLayout): void {
    this.layout = l;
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
    this.canvas.style.transition = reduced ? 'none' : FADE;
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

  /**
   * Draws one frame. A worker gets at most one frame in flight: a newer
   * frame replaces one still waiting, so a slow GPU drops frames instead
   * of falling behind the clock.
   */
  render(f: SceneFrame): void {
    if (!this.running || !this.layout) return;
    const frame = { ...f, pointerOn: this.reduced ? 0 : f.pointerOn };
    if (this.gl) {
      this.gl.render(frame);
      return;
    }
    this.sent += 1;
    if (this.inFlight) {
      if (this.queued) this.skipped += 1;
      this.queued = frame;
      return;
    }
    this.inFlight = true;
    this.post({ t: 'frame', frame });
  }

  /**
   * Share of frames dropped behind a busy worker since the last call, for
   * the quality check (a main-thread core shows its cost in frame times).
   */
  pressure(): number {
    const p = this.sent ? this.skipped / this.sent : 0;
    this.sent = 0;
    this.skipped = 0;
    return p;
  }

  stats(): { tier: number; dpr: number; points: number; worker: boolean } {
    return { tier: this.tier, dpr: this.size.dpr, points: this.size.points, worker: !this.gl };
  }

  /**
   * Test hook: the darkest composited pixel behind each box, over `ground`.
   * Only where the page draws itself; a worker's pixels are not readable here.
   */
  probe(
    boxes: Record<string, readonly Box[]>,
    ground: readonly [number, number, number],
  ): Record<string, { lum: number; x: number; y: number }> | null {
    return this.gl ? this.gl.probe(boxes, ground) : null;
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.running = false;
    this.gl?.dispose();
    this.post({ t: 'dispose' });
    this.worker = null;
    this.canvas.remove();
  }

  // -------------------------------------------------------------------------

  private post(m: SceneMessage, transfer: Transferable[] = []): void {
    this.worker?.postMessage(m, transfer);
  }

  private onReply(m: WorkerReply, lost: () => void): void {
    if (this.disposed) return;
    switch (m.t) {
      case 'ready':
        this.workerState = 'ready';
        break;
      case 'failed':
        if (this.workerState === 'ready') lost();
        this.workerState = 'failed';
        this.workerWhy = m.why;
        break;
      case 'lost':
        lost();
        break;
      case 'drawn': {
        this.inFlight = false;
        const next = this.queued;
        this.queued = null;
        if (next && this.running) {
          this.inFlight = true;
          this.post({ t: 'frame', frame: next });
        }
        break;
      }
    }
  }

  private applySize(): void {
    const l = this.layout;
    if (!l || this.disposed) return;
    const coarse = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
    this.size = sceneSize(l, this.tier, globalThis.devicePixelRatio || 1, coarse);
    if (this.gl) this.gl.setLayout(l, this.size);
    else this.post({ t: 'layout', layout: l, size: this.size });
  }
}
