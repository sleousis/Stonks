import { afterLoadAndIdle } from './sw-registration';

describe('afterLoadAndIdle', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  function fakeWindow(readyState: DocumentReadyState) {
    const listeners: (() => void)[] = [];
    const idle: (() => void)[] = [];
    const win = {
      document: { readyState },
      setTimeout: (cb: () => void, ms: number) => setTimeout(cb, ms),
      clearTimeout: (id: number) => clearTimeout(id),
      addEventListener: (_: string, fn: () => void) => listeners.push(fn),
      removeEventListener: () => undefined,
      requestIdleCallback: (cb: () => void) => idle.push(cb),
    } as unknown as Window;
    return { win, load: () => listeners.forEach((fn) => fn()), idle: () => idle.shift()?.() };
  }

  it('registers only after load, the delay and an idle moment', () => {
    const w = fakeWindow('loading');
    const fired = vi.fn();
    afterLoadAndIdle(w.win, 4000).subscribe(fired);
    vi.advanceTimersByTime(10_000);
    expect(fired).not.toHaveBeenCalled();
    w.load();
    vi.advanceTimersByTime(3999);
    w.idle();
    expect(fired).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    w.idle();
    expect(fired).toHaveBeenCalledTimes(1);
  });

  it('starts the delay at once when the page has already loaded', () => {
    const w = fakeWindow('complete');
    const fired = vi.fn();
    afterLoadAndIdle(w.win, 4000).subscribe(fired);
    vi.advanceTimersByTime(4000);
    w.idle();
    expect(fired).toHaveBeenCalledTimes(1);
  });
});
