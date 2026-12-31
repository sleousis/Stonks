/**
 * The landing page's one clock. It replays the sample day (the strip's Now
 * marker, the tape rows, the rising line), runs the Order flow background
 * when WebGL is there. The flow keeps cycling after the day has printed,
 * as the chosen mock does, and holds still while the halt prints. The scene
 * module (plain WebGL 2, a few kB) loads after first paint, its shaders
 * compile in the background, and the canvas fades in once they are linked:
 * nothing it does blocks the replay's frames.
 *
 * Without WebGL, with a failed import or a lost context, the page keeps
 * its still frame (an SVG of the same line) and the replay still runs.
 * Under reduced motion there is no loop: one settled frame, redrawn only
 * when something changes. The loop stops when the tab is hidden or the
 * hero scrolls out of view, and lowers its quality when frames run slow.
 * Frames are capped at 60 a second, so a 120 Hz screen does not draw twice
 * as often for the same motion.
 */
import { type FlowAnchors, type FlowLayout, type Box, measureFlow } from './layout';
import { type Replay, type ReplayState, STEP, T_NOW, easeStep } from './replay';
import type { OrderFlowScene, SceneColors } from './order-flow-scene';

/** What the page draws for one frame. */
export interface MotionView extends ReplayState {
  /** A row the visitor is reading, or -1. */
  focus: number;
}

export interface MotionHooks {
  /** The layer the canvas goes into. */
  layer: HTMLElement;
  /** The elements to measure. */
  anchors: () => FlowAnchors | null;
  /** New geometry: the page redraws its still frame. */
  onLayout: (layout: FlowLayout) => void;
  /** One frame of the replay, for the strip and the tape. */
  onView: (view: MotionView) => void;
  /** 'gl' once the canvas shows its first frame; 'still' when it never will. */
  onMode: (mode: 'gl' | 'still') => void;
  /** Reads the colour tokens. */
  colors: () => SceneColors;
}

/** Frames per quality check, and the frame rate under which quality drops. */
const SAMPLE_FRAMES = 20;
const MIN_FPS = 50;
/** Frames ignored after the scene starts (first uploads, the fade). */
const WARM_FRAMES = 10;
/** Good checks in a row before quality steps back up, and how often it may. */
const GOOD_RUNS = 4;
const MAX_STEPS_UP = 2;
/** The frame rate the loop never exceeds. */
const MAX_FPS = 60;
/** How long the shaders may take to link before the still frame stays. */
const READY_TIMEOUT_MS = 4000;

type SceneModule = typeof import('./order-flow-scene');

export class LandingMotion {
  private readonly win: Window;
  private readonly doc: Document;
  private layout: FlowLayout | null = null;
  private scene: OrderFlowScene | null = null;
  private reduced: boolean;
  private replayMs = 0;
  /** True when the scene shows one settled frame: reduced motion or slow frames. */
  private settled = false;
  private flow = 37;
  private running = false;
  private raf = 0;
  private lastTs = 0;
  private visible: boolean;
  private onscreen = true;
  private disposed = false;
  // Quality: tiers 0..3 in the scene, then 30 fps, then a still frame.
  private tier = 0;
  private fpsCap = 0;
  private warm = 0;
  private good = 0;
  private stepsUp = 0;
  private lastDrawn = 0;
  private frameSum = 0;
  private frameN = 0;
  // Focus: the row being read, and the day the line eases to for it.
  private focus = -1;
  private tween: { from: number; to: number; start: number; halt: [number, number] } | null = null;
  private shownDay = T_NOW;
  private shownHalt = 0;
  private readonly pointer = { x: -9999, y: -9999, tx: -9999, ty: -9999, on: 0, target: 0 };
  private readonly cleanups: (() => void)[] = [];
  private resizeQueued = false;
  /** Why the scene is off or settled early, for inspect(). */
  private why = '';

  constructor(
    private readonly hooks: MotionHooks,
    private readonly replay: Replay,
    win: Window = window,
    /** The person paused the picture before: it opens on the settled day. */
    private paused = false,
  ) {
    this.win = win;
    this.doc = win.document;
    const mq = win.matchMedia('(prefers-reduced-motion: reduce)');
    this.reduced = mq.matches;
    this.visible = !this.doc.hidden;
    this.listen(mq, 'change', () => this.setReduced(mq.matches));
    this.listen(this.doc, 'visibilitychange', () => {
      this.visible = !this.doc.hidden;
      if (this.visible) this.wake();
      else this.halt();
    });
    if ('IntersectionObserver' in win) {
      const io = new IntersectionObserver((entries) => {
        this.onscreen = entries.some((e) => e.isIntersecting);
        if (this.onscreen) this.wake();
        else this.halt();
      });
      io.observe(hooks.layer);
      this.cleanups.push(() => io.disconnect());
    }
    if ('ResizeObserver' in win) {
      const ro = new ResizeObserver(() => this.queueMeasure());
      // The layer's own size is set from the measure, so watch what moves it.
      const a = hooks.anchors();
      for (const el of a ? [a.layer, a.head, ...a.panels] : [hooks.layer]) ro.observe(el);
      this.cleanups.push(() => ro.disconnect());
    }
    // Theme: the OS scheme or the console's own switch.
    const scheme = win.matchMedia('(prefers-color-scheme: dark)');
    this.listen(scheme, 'change', () => this.repaint());
    if ('MutationObserver' in win) {
      const mo = new MutationObserver(() => this.repaint());
      mo.observe(this.doc.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
      this.cleanups.push(() => mo.disconnect());
    }
    this.listen(win, 'pointermove', (e) => this.onPointer(e as PointerEvent), { passive: true });
    this.listen(
      win,
      'pointerdown',
      (e) => {
        if ((e as PointerEvent).pointerType !== 'mouse') this.onPointer(e as PointerEvent, 1400);
      },
      { passive: true },
    );
    this.listen(this.doc.documentElement, 'pointerleave', () => (this.pointer.target = 0));
    this.doc.fonts?.ready.then(() => this.queueMeasure()).catch(() => undefined);

    this.measure();
    if (this.reduced || this.paused) this.replayMs = Infinity;
    this.emit();
    this.wake();
  }

  /** Loads the scene after first paint. Call once from the page. */
  boot(load: () => Promise<SceneModule> = () => import('./order-flow-scene')): Promise<void> {
    return new Promise<void>((resolve) => {
      const idle =
        (
          this.win as Window & {
            requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number;
          }
        ).requestIdleCallback ?? ((cb: () => void) => this.win.setTimeout(cb, 1));
      this.win.requestAnimationFrame(() =>
        idle(() => void this.loadScene(load).finally(resolve), { timeout: 300 }),
      );
    });
  }

  /** "Pause" and "Play" (WCAG 2.2.2): everything that moves by itself holds where it is. */
  setPaused(paused: boolean): void {
    if (this.disposed || paused === this.paused) return;
    this.paused = paused;
    if (paused) {
      this.halt();
      this.drawStill();
    }
    this.wake();
  }

  /** "Replay the day": the replay from the top, unless motion is reduced. */
  replayDay(): void {
    if (this.reduced || this.disposed) return;
    this.replayMs = 0;
    this.focus = -1;
    this.tween = null;
    this.emit();
    this.wake();
  }

  /**
   * A row is being read (hover, focus or tap), or none (-1). The strip and
   * the line step to that row's time and back to Now when it closes.
   */
  focusRow(index: number): void {
    if (this.disposed || index === this.focus) return;
    this.focus = index;
    const to = index >= 0 ? this.replay.rowTimes[index] : T_NOW;
    const haltTo = index >= 0 && index === this.replay.haltIndex ? 1 : 0;
    // While the day replays the replay leads; the row shows once it ends.
    if (this.reduced || this.paused || !this.state().done) {
      this.shownDay = to;
      this.shownHalt = haltTo;
      this.tween = null;
      this.emit();
      this.drawStill();
      return;
    }
    this.tween = { from: this.shownDay, to, start: -1, halt: [this.shownHalt, haltTo] };
    this.wake();
  }

  /** Test and capture hook: the scene's quality and a contrast probe. */
  inspect(): {
    mode: 'gl' | 'still';
    tier: number;
    fpsCap: number;
    running: boolean;
    reduced: boolean;
    dpr: number;
    points: number;
    /** True when a worker draws the scene. */
    worker: boolean;
    layout: FlowLayout | null;
    why: string;
    probe: (
      boxes: Record<string, readonly Box[]>,
    ) => Record<string, { lum: number; x: number; y: number }> | null;
  } {
    const stats = this.scene?.stats();
    return {
      mode: this.scene ? 'gl' : 'still',
      tier: this.tier,
      fpsCap: this.fpsCap,
      running: this.running,
      reduced: this.reduced,
      dpr: stats?.dpr ?? 0,
      points: stats?.points ?? 0,
      worker: (stats as { worker?: boolean } | undefined)?.worker ?? false,
      layout: this.layout,
      why: this.why,
      probe: (boxes) => {
        if (!this.scene) return null;
        this.render(0);
        const bg = getComputedStyle(this.hooks.layer).getPropertyValue('--bg').trim() || '#f6f7f9';
        const n = parseInt(bg.slice(1, 7), 16);
        return this.scene.probe(boxes, [(n >> 16) & 255, (n >> 8) & 255, n & 255]);
      },
    };
  }

  layoutNow(): FlowLayout | null {
    return this.layout;
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.halt();
    for (const off of this.cleanups.splice(0)) off();
    this.scene?.dispose();
    this.scene = null;
  }

  // -------------------------------------------------------------------------

  private async loadScene(load: () => Promise<SceneModule>): Promise<void> {
    if (this.disposed) return;
    try {
      const mod = await load();
      if (this.disposed) return;
      // The scene throws 'no WebGL 2' itself: a probe context would cost a second one.
      const scene = new mod.OrderFlowScene(this.hooks.layer, {
        rowTimes: this.replay.rowTimes,
        haltIndex: this.replay.haltIndex,
        colors: this.hooks.colors(),
        onLost: () => this.lose('context lost'),
      });
      scene.setReducedMotion(this.reduced);
      if (this.layout) scene.setLayout(this.layout);
      // The shaders link in the background: wait a frame at a time.
      if (!(await this.linked(scene))) {
        scene.dispose();
        if (!this.disposed) this.lose('shaders did not link in time');
        return;
      }
      if (this.disposed) {
        scene.dispose();
        return;
      }
      scene.start();
      this.scene = scene;
      this.warm = WARM_FRAMES;
      this.render(0);
      // Static first: the canvas fades in once its first frame exists.
      this.win.requestAnimationFrame(() => {
        if (this.scene !== scene) return;
        scene.show();
        this.hooks.onMode('gl');
      });
      this.wake();
    } catch (err) {
      this.lose(err instanceof Error ? err.message : String(err));
    }
  }

  /** Resolves true once the scene's programs are linked (a fake scene always is). */
  private linked(scene: OrderFlowScene): Promise<boolean> {
    const ready = (scene as Partial<Pick<OrderFlowScene, 'ready'>>).ready?.bind(scene);
    if (!ready) return Promise.resolve(true);
    const t0 = this.win.performance.now();
    return new Promise<boolean>((resolve, reject) => {
      const poll = () => {
        if (this.disposed) return resolve(false);
        try {
          if (ready()) return resolve(true);
        } catch (err) {
          return reject(err);
        }
        if (this.win.performance.now() - t0 > READY_TIMEOUT_MS) return resolve(false);
        this.win.requestAnimationFrame(poll);
      };
      poll();
    });
  }

  private lose(why: string): void {
    this.why = why; // kept for inspect(); the still frame needs no alarm
    this.scene?.dispose();
    this.scene = null;
    this.hooks.onMode('still');
  }

  private listen(
    target: EventTarget,
    type: string,
    fn: (e: Event) => void,
    opts?: AddEventListenerOptions,
  ): void {
    target.addEventListener(type, fn, opts);
    this.cleanups.push(() => target.removeEventListener(type, fn, opts));
  }

  private onPointer(e: PointerEvent, release = 0): void {
    const r = this.hooks.layer.getBoundingClientRect();
    const p = this.pointer;
    p.tx = e.clientX - r.left;
    p.ty = e.clientY - r.top;
    p.target = p.tx >= 0 && p.ty >= 0 && p.tx <= r.width && p.ty <= r.height ? 1 : 0;
    if (p.x < -9000) {
      p.x = p.tx;
      p.y = p.ty;
    }
    if (release) this.win.setTimeout(() => (p.target = 0), release);
  }

  private setReduced(reduced: boolean): void {
    this.reduced = reduced;
    this.scene?.setReducedMotion(reduced);
    if (reduced) {
      this.halt();
      this.replayMs = Infinity;
      this.tween = null;
      this.shownDay = this.focus >= 0 ? this.replay.rowTimes[this.focus] : T_NOW;
      this.emit();
      this.drawStill();
    } else {
      this.wake();
    }
  }

  private repaint(): void {
    this.scene?.setColors(this.hooks.colors());
    if (!this.running) this.drawStill();
  }

  private queueMeasure(): void {
    if (this.resizeQueued || this.disposed) return;
    this.resizeQueued = true;
    this.win.requestAnimationFrame(() => {
      this.resizeQueued = false;
      this.measure();
      if (!this.running) this.drawStill();
    });
  }

  private measure(): void {
    const anchors = this.hooks.anchors();
    const layout = anchors ? measureFlow(anchors) : null;
    if (!layout) return;
    this.layout = layout;
    this.hooks.onLayout(layout);
    this.scene?.setLayout(layout);
  }

  /** The replay state with any row focus laid over it. */
  private state(): ReplayState {
    return this.replay.at(this.replayMs);
  }

  private view(): MotionView {
    const s = this.state();
    if (s.done && (this.focus >= 0 || this.tween)) {
      return { ...s, day: this.shownDay, halt: this.shownHalt, focus: this.focus };
    }
    return { ...s, focus: this.focus };
  }

  private emit(): MotionView {
    const v = this.view();
    if (!this.tween && v.done && this.focus < 0) this.shownDay = v.day;
    this.hooks.onView(v);
    return v;
  }

  private render(dt: number): void {
    const v = this.emit();
    if (!this.scene) return;
    const p = this.pointer;
    if (dt > 0) {
      const e = 1 - Math.exp(-dt * 6);
      p.on += (p.target - p.on) * (1 - Math.exp(-dt * 3));
      p.x += (p.tx - p.x) * e;
      p.y += (p.ty - p.y) * e;
    }
    const quiet = this.reduced || this.settled ? 1 : 0;
    this.scene.render({
      day: v.day,
      halt: v.halt,
      print: v.print,
      flow: this.flow,
      quiet,
      pointerX: p.x,
      pointerY: p.y,
      pointerOn: p.on * (1 - quiet),
    });
  }

  private drawStill(): void {
    if (this.disposed) return;
    this.render(0);
  }

  /** True while something still moves. */
  private moving(): boolean {
    if (this.reduced || this.settled || this.paused) return false;
    if (this.tween) return true;
    if (!this.state().done) return true;
    // The flow keeps cycling while the hero is visible; only the scene needs it.
    return !!this.scene;
  }

  private wake(): void {
    if (this.disposed) return;
    if (!this.moving() || this.running || !this.visible || !this.onscreen) {
      if (!this.running) this.drawStill();
      return;
    }
    this.running = true;
    this.lastTs = this.win.performance.now();
    this.lastDrawn = 0; // a resumed clock carries on, it does not jump
    this.raf = this.win.requestAnimationFrame((ts) => this.frame(ts));
  }

  private halt(): void {
    this.running = false;
    if (this.raf) this.win.cancelAnimationFrame(this.raf);
    this.raf = 0;
  }

  private frame(ts: number): void {
    this.raf = 0;
    if (!this.running) return;
    const dt = Math.min(0.1, Math.max(0, (ts - this.lastTs) / 1000));
    this.lastTs = ts;
    const cap = this.fpsCap || MAX_FPS;
    if (this.lastDrawn && ts - this.lastDrawn < 1000 / cap - 2) {
      this.raf = this.win.requestAnimationFrame((t) => this.frame(t));
      return;
    }
    const step = this.lastDrawn ? Math.min(0.1, (ts - this.lastDrawn) / 1000) : dt;
    this.lastDrawn = ts;

    const before = this.state();
    if (!before.done) this.replayMs += step * 1000;
    const s = this.state();
    this.flow += step * (1 - s.halt); // the halt holds the whole flow
    if (this.tween) {
      if (this.tween.start < 0) this.tween.start = ts;
      const p = Math.min(1, (ts - this.tween.start) / STEP);
      const e = easeStep(p);
      this.shownDay = this.tween.from + (this.tween.to - this.tween.from) * e;
      this.shownHalt = this.tween.halt[0] + (this.tween.halt[1] - this.tween.halt[0]) * e;
      if (p >= 1) this.tween = null;
    }
    this.render(step);
    this.adapt(step);

    if (!this.moving()) {
      this.running = false;
      return;
    }
    this.raf = this.win.requestAnimationFrame((t) => this.frame(t));
  }

  /**
   * Quality tiers: measured over 20 frames after a short warm-up, one step
   * down each time. Steady good frames step back up, at most twice, so a
   * hitch at start does not cost quality for good.
   */
  private adapt(dt: number): void {
    if (!this.scene || dt <= 0) return;
    if (this.warm > 0) {
      this.warm -= 1;
      return;
    }
    this.frameSum += dt;
    this.frameN += 1;
    if (this.frameN < SAMPLE_FRAMES) return;
    // A worker that drops frames is as slow as a long frame here: count a
    // quarter of frames dropped as running at 30 fps.
    const dropped = (this.scene as Partial<Pick<OrderFlowScene, 'pressure'>>).pressure?.() ?? 0;
    const avg = Math.max(this.frameSum / this.frameN, dropped > 0.25 ? 1 / 30 : 0);
    this.frameSum = 0;
    this.frameN = 0;
    if (this.fpsCap) {
      // Even at 30 fps the device keeps up poorly: settle to the last frame.
      if (avg > 1 / 26) this.giveUp();
      return;
    }
    if (avg <= 1 / MIN_FPS) {
      this.good = avg < 1 / 55 ? this.good + 1 : 0;
      if (this.good >= GOOD_RUNS && this.tier > 0 && this.stepsUp < MAX_STEPS_UP) {
        this.good = 0;
        this.stepsUp += 1;
        this.tier -= 1;
        this.scene.setQuality(this.tier);
      }
      return;
    }
    this.good = 0;
    if (this.tier < 3) {
      this.tier += 1;
      this.scene.setQuality(this.tier);
    } else {
      this.fpsCap = 30;
    }
  }

  private giveUp(): void {
    this.why = 'slow frames: settled to the still frame';
    this.replayMs = Infinity;
    this.settled = true;
    this.halt();
    this.drawStill();
  }
}
