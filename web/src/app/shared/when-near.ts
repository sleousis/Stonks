import { DestroyRef, ElementRef, afterNextRender, inject } from '@angular/core';

/** How far below the window a section may be when its data is asked for. */
const NEAR = '300px 0px';

/**
 * Run `fn` once, when the calling component is on screen or about to be, so
 * a phone does not load what it has not scrolled to. At once where the
 * browser cannot tell. Call it from a constructor.
 */
export function whenNear(fn: () => void): void {
  if (typeof IntersectionObserver !== 'function') {
    fn();
    return;
  }
  const host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  const observer = new IntersectionObserver(
    (entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      observer.disconnect();
      fn();
    },
    { rootMargin: NEAR },
  );
  inject(DestroyRef).onDestroy(() => observer.disconnect());
  afterNextRender(() => observer.observe(host));
}
