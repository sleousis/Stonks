import { ReadingAnchor } from './reading-anchor';

/** A div whose scrollTop can be set (jsdom does no layout). */
function scrollBox(): HTMLDivElement {
  const box = document.createElement('div');
  let top = 0;
  Object.defineProperty(box, 'scrollTop', {
    configurable: true,
    get: () => top,
    set: (v: number) => (top = v),
  });
  return box;
}

/**
 * A transcript of messages stacked in a box. `heights` change to act out a
 * rotation: the same messages wrap to more or fewer lines. Rects are worked
 * out from scrollTop, as the browser would.
 */
function transcript(heights: number[]) {
  const box = scrollBox();
  const sizes = [...heights];
  const items = sizes.map((_, i) => {
    const a = document.createElement('article');
    a.setAttribute('data-key', `m${i}`);
    box.appendChild(a);
    return a;
  });
  box.getBoundingClientRect = () => ({ top: 100 }) as DOMRect;
  items.forEach((a, i) => {
    a.getBoundingClientRect = () => {
      const top = 100 + sizes.slice(0, i).reduce((s, h) => s + h, 0) - box.scrollTop;
      return { top, bottom: top + sizes[i] } as DOMRect;
    };
  });
  return {
    box,
    items,
    resize(next: number[]) {
      next.forEach((h, i) => (sizes[i] = h));
    },
  };
}

describe('ReadingAnchor', () => {
  it('CHAT-PHONE-15: after a rotation the message at the top of the screen stays in the same place', () => {
    const t = transcript([300, 300, 300, 300]);
    t.box.scrollTop = 350; // m1 is the top message, 50 px of it scrolled away
    const anchor = new ReadingAnchor(() => t.box);
    anchor.note();
    // Landscape: each message is half as tall, so the old scrollTop shows m2.
    t.resize([150, 150, 150, 150]);
    anchor.restore();
    expect(t.items[1].getBoundingClientRect().top - 100).toBe(-50);
    expect(t.box.scrollTop).toBe(200);
  });

  it('CHAT-PHONE-15: back to portrait it returns to the same message', () => {
    const t = transcript([150, 150, 150, 150]);
    t.box.scrollTop = 310; // m2 at -10
    const anchor = new ReadingAnchor(() => t.box);
    anchor.note();
    t.resize([300, 300, 300, 300]);
    anchor.restore();
    expect(t.items[2].getBoundingClientRect().top - 100).toBe(-10);
  });

  it('nothing noted or the message gone: restore leaves the scroll alone', () => {
    const t = transcript([100, 100]);
    t.box.scrollTop = 40;
    const anchor = new ReadingAnchor(() => t.box);
    anchor.restore();
    expect(t.box.scrollTop).toBe(40);
    anchor.note();
    t.items[0].remove();
    t.box.scrollTop = 40;
    anchor.restore();
    expect(t.box.scrollTop).toBe(40);
  });

  it('an empty transcript notes nothing', () => {
    const box = scrollBox();
    const anchor = new ReadingAnchor(() => box);
    anchor.note();
    anchor.restore();
    expect(box.scrollTop).toBe(0);
  });
});
