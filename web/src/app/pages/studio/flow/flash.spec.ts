import { FLASH_MS, flashChanged } from './flash';

function stage(): HTMLElement {
  const root = document.createElement('div');
  root.innerHTML = `
    <button data-block="rsi"><app-block-value>41</app-block-value></button>
    <button data-block="avg"><app-block-value>182</app-block-value></button>
    <svg><path data-wire-to="rsi"></path><path data-wire-to="avg"></path></svg>`;
  return root;
}

function motion(reduce: boolean): void {
  vi.stubGlobal('matchMedia', () => ({ matches: reduce }) as MediaQueryList);
}

describe('flashChanged (REQ-FLOW-MAP-7)', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('flashes the figure and the connections of each changed block once, in opacity only', () => {
    motion(false);
    const root = stage();
    const calls: { el: Element; frames: Keyframe[]; options: KeyframeAnimationOptions }[] = [];
    for (const el of root.querySelectorAll('app-block-value, path')) {
      (el as Element & { animate: unknown }).animate = (
        frames: Keyframe[],
        options: KeyframeAnimationOptions,
      ) => {
        calls.push({ el, frames, options });
        return {} as Animation;
      };
    }
    expect(flashChanged(root, new Set(['rsi']))).toBe(2);
    expect(
      calls.map(
        (c) =>
          c.el.closest('[data-block]')?.getAttribute('data-block') ??
          c.el.getAttribute('data-wire-to'),
      ),
    ).toEqual(['rsi', 'rsi']);
    for (const c of calls) {
      expect(c.frames.every((f) => Object.keys(f).every((k) => k === 'opacity'))).toBe(true);
      expect(c.options.duration).toBe(FLASH_MS);
      expect(FLASH_MS).toBeGreaterThanOrEqual(150);
      expect(FLASH_MS).toBeLessThanOrEqual(320);
    }
  });

  it('moves nothing when the person asked for reduced motion', () => {
    motion(true);
    const root = stage();
    const animate = vi.fn();
    for (const el of root.querySelectorAll('app-block-value, path')) {
      (el as Element & { animate: unknown }).animate = animate;
    }
    expect(flashChanged(root, new Set(['rsi', 'avg']))).toBe(0);
    expect(animate).not.toHaveBeenCalled();
  });
});
