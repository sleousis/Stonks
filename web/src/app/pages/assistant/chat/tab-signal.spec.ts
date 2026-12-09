import { COPY } from './copy';
import { TabSignal } from './tab-signal';

function fakeDoc(hidden = true) {
  const listeners: (() => void)[] = [];
  const doc = {
    title: 'Assistant · Stonks',
    visibilityState: hidden ? 'hidden' : 'visible',
    addEventListener: (_: string, fn: () => void) => listeners.push(fn),
    removeEventListener: () => undefined,
    show() {
      this.visibilityState = 'visible';
      listeners.forEach((fn) => fn());
    },
  };
  return doc;
}

describe('TabSignal', () => {
  it('C-LIVE-7: a hidden tab gets "(Answer ready)" when the answer finishes, gone when shown', () => {
    const doc = fakeDoc();
    const sig = new TabSignal(doc as unknown as Document);
    sig.update(true, false);
    expect(doc.title).toBe('Assistant · Stonks');
    sig.update(false, false);
    expect(doc.title).toBe(`${COPY['C-LIVE-7']} Assistant · Stonks`);
    doc.show();
    expect(doc.title).toBe('Assistant · Stonks');
  });

  it('C-LIVE-8: a card waiting for you says "(Needs your answer)"', () => {
    const doc = fakeDoc();
    const sig = new TabSignal(doc as unknown as Document);
    sig.update(true, false);
    sig.update(false, true);
    expect(doc.title).toBe(`${COPY['C-LIVE-8']} Assistant · Stonks`);
    sig.dispose();
    expect(doc.title).toBe('Assistant · Stonks');
  });

  it('a visible tab is never retitled', () => {
    const doc = fakeDoc(false);
    const sig = new TabSignal(doc as unknown as Document);
    sig.update(true, false);
    sig.update(false, false);
    expect(doc.title).toBe('Assistant · Stonks');
  });
});
