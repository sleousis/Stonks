import { LandingMotion, type MotionHooks, type MotionView } from './motion';
import { T_NOW, buildReplay } from './replay';

/** A window with a hand-cranked frame clock and a switchable reduced-motion query. */
function fakeWindow(reduced = false) {
  const frames = new Map<number, FrameRequestCallback>();
  let next = 1;
  let now = 0;
  const queries = new Map<string, { matches: boolean; listeners: (() => void)[] }>();
  const query = (q: string) => {
    if (!queries.has(q)) {
      queries.set(q, { matches: q.includes('reduced-motion') ? reduced : false, listeners: [] });
    }
    const s = queries.get(q)!;
    return {
      get matches() {
        return s.matches;
      },
      addEventListener: (_: string, fn: () => void) => s.listeners.push(fn),
      removeEventListener: () => undefined,
    };
  };
  const win = {
    document,
    matchMedia: query,
    performance: { now: () => now },
    requestAnimationFrame: (cb: FrameRequestCallback) => {
      frames.set(next, cb);
      return next++;
    },
    cancelAnimationFrame: (id: number) => frames.delete(id),
    setTimeout: (cb: () => void) => {
      cb();
      return 0;
    },
    requestIdleCallback: (cb: () => void) => cb(),
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  } as unknown as Window;
  return {
    win,
    pending: () => frames.size,
    /** Runs the queued frames at +ms. */
    tick(ms = 16) {
      now += ms;
      const run = [...frames.values()];
      frames.clear();
      for (const cb of run) cb(now);
    },
    setReduced(on: boolean) {
      const s = queries.get('(prefers-reduced-motion: reduce)')!;
      s.matches = on;
      s.listeners.forEach((fn) => fn());
    },
  };
}

function hooks() {
  const views: MotionView[] = [];
  const modes: string[] = [];
  const h: MotionHooks = {
    layer: document.createElement('div'),
    anchors: () => null,
    onLayout: () => undefined,
    onView: (v) => views.push(v),
    onMode: (m) => modes.push(m),
    colors: () => ({ ink: '#0e1116', grey: '#59616e', line: '#2a3ee0', halt: '#c22d2d' }),
  };
  return { h, views, modes, last: () => views[views.length - 1] };
}

class FakeScene {
  static made: FakeScene[] = [];
  renders = 0;
  disposed = false;
  quality = 0;
  constructor() {
    FakeScene.made.push(this);
  }
  setReducedMotion = vi.fn();
  setLayout = vi.fn();
  setColors = vi.fn();
  setQuality(t: number) {
    this.quality = t;
  }
  start = vi.fn();
  stop = vi.fn();
  show = vi.fn();
  render() {
    this.renders += 1;
  }
  stats() {
    return { tier: this.quality, dpr: 1, points: 2000 };
  }
  probe() {
    return {};
  }
  dispose() {
    this.disposed = true;
  }
}

const replay = buildReplay(['15:12:04', '16:04:17', '17:15:22'], 1);
/** A scene whose programs link after `linkFrames` polls. */
class SlowScene extends FakeScene {
  static linkFrames = 3;
  polls = 0;
  ready() {
    this.polls += 1;
    return this.polls > SlowScene.linkFrames;
  }
}

const sceneModule = (supported = true, Scene: typeof FakeScene = FakeScene) =>
  Promise.resolve({
    OrderFlowScene: supported
      ? Scene
      : class {
          constructor() {
            throw new Error('no WebGL 2');
          }
        },
  } as unknown as typeof import('./order-flow-scene'));

describe('LandingMotion', () => {
  beforeEach(() => (FakeScene.made = []));

  it('replays the day from pre-open and stops once it has printed', () => {
    const w = fakeWindow();
    const { h, last } = hooks();
    const m = new LandingMotion(h, replay, w.win);
    expect(last()).toMatchObject({ day: 0, printed: -1, done: false });
    for (let i = 0; i < 400 && w.pending(); i++) w.tick(50);
    expect(last()).toMatchObject({ printed: 2, done: true });
    expect(last().day).toBeCloseTo(T_NOW);
    // Without a scene there is nothing left to settle: the loop has ended.
    expect(w.pending()).toBe(0);
    m.dispose();
  });

  it('shows the settled day at once under reduced motion, with no loop', () => {
    const w = fakeWindow(true);
    const { h, last } = hooks();
    const m = new LandingMotion(h, replay, w.win);
    expect(last()).toMatchObject({ done: true, printed: 2 });
    expect(w.pending()).toBe(0);
    m.replayDay();
    expect(w.pending()).toBe(0);
    // Reading a row still moves Now to its time, without motion.
    m.focusRow(1);
    expect(last().day).toBeCloseTo(replay.rowTimes[1]);
    expect(last().halt).toBe(1);
    m.focusRow(-1);
    expect(last().day).toBeCloseTo(T_NOW);
    m.dispose();
  });

  it('settles to a still frame when reduced motion is switched on mid replay', () => {
    const w = fakeWindow();
    const { h, last } = hooks();
    const m = new LandingMotion(h, replay, w.win);
    w.tick(16);
    w.setReduced(true);
    expect(last()).toMatchObject({ done: true });
    expect(w.pending()).toBe(0);
    m.dispose();
  });

  it('steps Now to a row being read and back, once the day has printed', () => {
    const w = fakeWindow();
    const { h, last } = hooks();
    const m = new LandingMotion(h, replay, w.win);
    for (let i = 0; i < 400 && w.pending(); i++) w.tick(50);
    m.focusRow(0);
    for (let i = 0; i < 20 && w.pending(); i++) w.tick(50);
    expect(last().focus).toBe(0);
    expect(last().day).toBeCloseTo(replay.rowTimes[0]);
    m.focusRow(-1);
    for (let i = 0; i < 20 && w.pending(); i++) w.tick(50);
    expect(last().day).toBeCloseTo(T_NOW);
    m.dispose();
  });

  it('keeps the still frame when there is no WebGL', async () => {
    const w = fakeWindow();
    const { h, modes } = hooks();
    const m = new LandingMotion(h, replay, w.win);
    const booted = m.boot(() => sceneModule(false));
    w.tick();
    await booted;
    expect(modes).toEqual(['still']);
    expect(FakeScene.made).toHaveLength(0);
    expect(m.inspect()).toMatchObject({ mode: 'still', why: 'no WebGL 2' });
    m.dispose();
  });

  it('keeps the still frame when the scene fails to load', async () => {
    const w = fakeWindow();
    const { h, modes } = hooks();
    const m = new LandingMotion(h, replay, w.win);
    const booted = m.boot(() => Promise.reject(new Error('offline')));
    w.tick();
    await booted;
    expect(modes).toEqual(['still']);
    m.dispose();
  });

  it('runs the scene, lowers quality when frames are slow, and disposes it', async () => {
    const w = fakeWindow();
    const { h, modes } = hooks();
    const m = new LandingMotion(h, replay, w.win);
    const booted = m.boot(() => sceneModule());
    w.tick();
    await booted;
    w.tick(16);
    expect(modes).toEqual(['gl']);
    const scene = FakeScene.made[0];
    expect(scene.renders).toBeGreaterThan(0);
    // After the warm-up, twenty frames at 25 fps: one tier down.
    for (let i = 0; i < 30; i++) w.tick(40);
    expect(scene.quality).toBe(1);
    expect(m.inspect()).toMatchObject({ mode: 'gl', tier: 1 });
    // Steady 60 fps steps back up.
    for (let i = 0; i < 100; i++) w.tick(16.7);
    expect(scene.quality).toBe(0);
    m.dispose();
    expect(scene.disposed).toBe(true);
    expect(w.pending()).toBe(0);
  });

  it('keeps the flow cycling after the day has printed while a scene runs', async () => {
    const w = fakeWindow();
    const { h, last } = hooks();
    const m = new LandingMotion(h, replay, w.win);
    const booted = m.boot(() => sceneModule());
    w.tick();
    await booted;
    for (let i = 0; i < 400; i++) w.tick(16);
    expect(last()).toMatchObject({ done: true });
    // The day has printed, and the loop is still there: no settle.
    expect(w.pending()).toBe(1);
    const renders = FakeScene.made[0].renders;
    for (let i = 0; i < 30; i++) w.tick(16);
    expect(FakeScene.made[0].renders).toBeGreaterThan(renders);
    m.dispose();
    expect(w.pending()).toBe(0);
  });

  it('waits for the shaders to link before it shows the canvas', async () => {
    const w = fakeWindow();
    const { h, modes } = hooks();
    const m = new LandingMotion(h, replay, w.win);
    const booted = m.boot(() => sceneModule(true, SlowScene));
    w.tick();
    // The replay keeps running while the scene links.
    for (let i = 0; i < SlowScene.linkFrames; i++) {
      await Promise.resolve();
      w.tick();
      expect(modes).toEqual([]);
    }
    await Promise.resolve();
    w.tick();
    await booted;
    w.tick();
    expect(modes).toEqual(['gl']);
    expect(FakeScene.made[0].renders).toBeGreaterThan(0);
    m.dispose();
  });

  it('draws at most 60 frames a second on a fast screen', async () => {
    const w = fakeWindow();
    const { h } = hooks();
    const m = new LandingMotion(h, replay, w.win);
    const booted = m.boot(() => sceneModule());
    w.tick();
    await booted;
    w.tick(8);
    const scene = FakeScene.made[0];
    const before = scene.renders;
    for (let i = 0; i < 120; i++) w.tick(1000 / 120);
    expect(scene.renders - before).toBeLessThanOrEqual(61);
    expect(scene.renders - before).toBeGreaterThan(50);
    m.dispose();
  });

  it('pauses while the tab is hidden', () => {
    const w = fakeWindow();
    const { h } = hooks();
    const m = new LandingMotion(h, replay, w.win);
    expect(w.pending()).toBe(1);
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
    document.dispatchEvent(new Event('visibilitychange'));
    expect(w.pending()).toBe(0);
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => false });
    document.dispatchEvent(new Event('visibilitychange'));
    expect(w.pending()).toBe(1);
    m.dispose();
  });

  it('holds where it is while paused, and carries on from there', () => {
    const w = fakeWindow();
    const { h, last } = hooks();
    const m = new LandingMotion(h, replay, w.win);
    for (let i = 0; i < 20; i++) w.tick(50);
    m.setPaused(true);
    const held = last().day;
    expect(last().done).toBe(false);
    expect(w.pending()).toBe(0);
    m.setPaused(false);
    for (let i = 0; i < 400 && w.pending(); i++) w.tick(50);
    expect(last().day).toBeGreaterThan(held);
    expect(last().done).toBe(true);
    m.dispose();
  });

  it('opens on the settled day when it was paused before', () => {
    const w = fakeWindow();
    const { h, last } = hooks();
    const m = new LandingMotion(h, replay, w.win, true);
    expect(last()).toMatchObject({ printed: 2, done: true });
    expect(w.pending()).toBe(0);
    m.dispose();
  });
});
