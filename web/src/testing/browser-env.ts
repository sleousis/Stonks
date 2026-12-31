// Test setup (angular.json "setupFiles"): the parts of the jsdom browser the
// specs rely on, made the same for every spec file.

const FRAME_MS = 16;

/** Under Vitest the globals and the document's own window are two objects. */
const windows = [globalThis, document.defaultView] as unknown as Record<string, unknown>[];

for (const win of windows) {
  // jsdom 31.1 added matchMedia. With it every count-up animates, so a page
  // spec would read a figure halfway. A spec that needs one stubs its own.
  win['matchMedia'] = undefined;

  // jsdom 31.1 and later draw all frames from one shared timer. A frame asked
  // for under vi.useFakeTimers() leaves that timer waiting for ever, and every
  // later spec in the same window gets no frames. Here each frame has its own.
  win['requestAnimationFrame'] = (callback: FrameRequestCallback) =>
    setTimeout(() => callback(performance.now()), FRAME_MS);
  win['cancelAnimationFrame'] = (handle: ReturnType<typeof setTimeout>) => clearTimeout(handle);
}

// The browser of someone who signed in: the console asks who they are only
// when it holds this cookie (SessionService). A spec about a visitor drops it.
beforeEach(() => {
  document.cookie = 'stonks_csrf=test; path=/';
});

export {};
