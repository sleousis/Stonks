/** The flash of a changed value: within the 150 to 320 ms DESIGN.md allows. */
export const FLASH_MS = 280;

/** True when the person asked their system for less motion. */
export function reducedMotion(): boolean {
  return globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
}

/**
 * When values settle, the figures and the connections of the blocks that
 * changed flash once in opacity, and nothing else moves (REQ-FLOW-MAP-7).
 * Reduced motion turns it off. Returns how many parts flashed.
 *
 * A block is found by `data-block`, its figure is the `app-block-value`
 * inside it, and a connection into it carries `data-wire-to`.
 */
export function flashChanged(root: HTMLElement, ids: ReadonlySet<string>): number {
  if (!ids.size || reducedMotion()) return 0;
  let flashed = 0;
  for (const id of ids) {
    const safe = CSS.escape(id);
    const parts = root.querySelectorAll<Element>(
      `[data-block="${safe}"] app-block-value, [data-wire-to="${safe}"]`,
    );
    for (const part of parts) {
      if (typeof part.animate !== 'function') continue;
      part.animate([{ opacity: 0.25 }, { opacity: 1 }], {
        duration: FLASH_MS,
        easing: 'cubic-bezier(0.22, 1, 0.36, 1)',
      });
      flashed++;
    }
  }
  return flashed;
}
