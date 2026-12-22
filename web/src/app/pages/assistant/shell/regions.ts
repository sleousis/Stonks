/**
 * The page regions F6 and Shift+F6 move between (CHAT-KEY-9, WCAG 2.1.1), in
 * order. Other `data-region` marks (the model switch strip) are not stops.
 */
export const REGIONS = ['list', 'header', 'transcript', 'composer'] as const;

const SELECTOR = REGIONS.map((r) => `[data-region="${r}"]`).join(', ');

/** Laid out on screen: a phone's hidden list or a closed panel is skipped. */
export function shown(el: HTMLElement): boolean {
  return el.offsetParent !== null || el.getClientRects().length > 0;
}

/**
 * The element F6 (step 1) or Shift+F6 (step -1) focuses next, or null when no
 * region shows. The composer region hands focus to its text box; any other
 * region takes focus itself.
 */
export function nextRegion(
  root: ParentNode,
  active: Element | null,
  step: 1 | -1,
  visible: (el: HTMLElement) => boolean = shown,
): HTMLElement | null {
  const regions = [...root.querySelectorAll<HTMLElement>(SELECTOR)].filter(visible);
  if (!regions.length) return null;
  const now = regions.findIndex((r) => active !== null && r.contains(active));
  const at = now < 0 ? (step === 1 ? 0 : regions.length - 1) : now + step;
  const next = regions[(at + regions.length) % regions.length];
  const box = next.matches('[data-region="composer"]')
    ? next.querySelector<HTMLElement>('textarea')
    : null;
  if (box) return box;
  if (!next.hasAttribute('tabindex')) next.setAttribute('tabindex', '-1');
  return next;
}
