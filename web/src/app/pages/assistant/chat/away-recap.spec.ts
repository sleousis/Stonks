import { AwayRecap } from './away-recap';
import { type ChatState, initialState, newMessage } from './chat-state';
import { COPY } from './copy';

function fakeDoc() {
  const listeners: (() => void)[] = [];
  return {
    visibilityState: 'hidden',
    addEventListener: (_: string, fn: () => void) => listeners.push(fn),
    removeEventListener: () => undefined,
    show() {
      this.visibilityState = 'visible';
      listeners.forEach((fn) => fn());
    },
  };
}

function chat(turns: number): ChatState {
  const messages = [];
  for (let i = 0; i < turns; i++) {
    messages.push(newMessage({ key: `u${i}`, role: 'user', id: i * 2 + 1 }));
    messages.push(newMessage({ key: `a${i}`, role: 'assistant', id: i * 2 + 2 }));
  }
  messages[messages.length - 1] = {
    ...messages[messages.length - 1],
    summary: {
      elapsedMs: 63_000,
      steps: 4,
      completionTokens: 2100,
      tokensPerSecond: 38,
      changes: 1,
    },
  };
  return { ...initialState('cnv_1'), messages };
}

describe('AwayRecap', () => {
  it('C-LIVE-6: an answer that finished while hidden is recapped when you come back', () => {
    const doc = fakeDoc();
    const recap = new AwayRecap(doc as unknown as Document);
    recap.update(chat(3), true);
    recap.update(chat(3), false);
    expect(recap.line()).toBeNull();
    doc.show();
    expect(recap.line()).toBe(COPY['C-LIVE-6']('1 m 3 s', 4, 1));
    recap.dismiss();
    expect(recap.line()).toBeNull();
  });

  it('needs three turns, and a send dismisses it', () => {
    const doc = fakeDoc();
    const short = new AwayRecap(doc as unknown as Document);
    short.update(chat(2), true);
    short.update(chat(2), false);
    doc.show();
    expect(short.line()).toBeNull();

    const doc2 = fakeDoc();
    const recap = new AwayRecap(doc2 as unknown as Document);
    recap.dismissOnSend(chat(3).messages);
    recap.update(chat(3), true);
    recap.update(chat(3), false);
    doc2.show();
    expect(recap.line()).not.toBeNull();
    recap.dismissOnSend(chat(4).messages);
    expect(recap.line()).toBeNull();
  });
});
