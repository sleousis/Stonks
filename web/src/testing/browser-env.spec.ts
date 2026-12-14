import { motionAllowed } from '../app/shared/ui/count-up';

/** The window jsdom made; under Vitest it is not the same object as `globalThis`. */
const page = () => document.defaultView!;
const frame = (win: Pick<Window, 'requestAnimationFrame'>) =>
  new Promise<number>((resolve) => win.requestAnimationFrame(resolve));

describe('the test browser', () => {
  afterEach(() => vi.useRealTimers());

  it('answers no media query unless a spec stubs one, so nothing animates', () => {
    expect(typeof globalThis.matchMedia).toBe('undefined');
    expect(typeof page().matchMedia).toBe('undefined');
    expect(motionAllowed()).toBe(false);
  });

  it('still draws frames after a spec left one waiting on fake timers', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const lost = vi.fn();
    page().requestAnimationFrame(lost);
    vi.useRealTimers();
    expect(await frame(page())).toBeGreaterThan(0);
    expect(await frame(globalThis as unknown as Window)).toBeGreaterThan(0);
    expect(lost).not.toHaveBeenCalled();
  });

  it('does not run a cancelled frame', async () => {
    const cancelled = vi.fn();
    page().cancelAnimationFrame(page().requestAnimationFrame(cancelled));
    await frame(page());
    expect(cancelled).not.toHaveBeenCalled();
  });
});
