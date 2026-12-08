import { Observable } from 'rxjs';

/** How long after the page's `load` the service worker waits before it installs. */
export const SW_DELAY_MS = 4000;

type IdleWindow = Window & {
  requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number;
  cancelIdleCallback?: (id: number) => void;
};

/**
 * When the service worker registers: after the page has loaded, a few
 * seconds more, and an idle moment. Its first install fetches every chunk
 * of the app (about 250 requests); registered as soon as the app was
 * stable, that prefetch held the landing page's own requests back by about
 * 1.5 s (trace of 2026-12-07). Later visits are served from its cache.
 */
export function afterLoadAndIdle(
  win: IdleWindow = window,
  delayMs = SW_DELAY_MS,
): Observable<void> {
  return new Observable<void>((sub) => {
    let timer = 0;
    let idle = 0;
    const done = () => {
      sub.next();
      sub.complete();
    };
    const wait = () => {
      timer = win.setTimeout(() => {
        if (win.requestIdleCallback) idle = win.requestIdleCallback(done, { timeout: 5000 });
        else done();
      }, delayMs);
    };
    if (win.document.readyState === 'complete') wait();
    else win.addEventListener('load', wait, { once: true });
    return () => {
      win.removeEventListener('load', wait);
      win.clearTimeout(timer);
      if (idle) win.cancelIdleCallback?.(idle);
    };
  });
}
