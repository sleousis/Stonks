import { PresenceReporter } from './presence';

function fakeDoc(state: 'visible' | 'hidden') {
  const target = new EventTarget();
  const doc = Object.assign(target, { visibilityState: state }) as unknown as Document & {
    visibilityState: string;
  };
  return { doc, win: new EventTarget() as unknown as Window };
}

describe('PresenceReporter', () => {
  it('CHAT-PHONE-10: a tab says when it comes into sight and when it leaves', async () => {
    const { doc, win } = fakeDoc('visible');
    const send = vi.fn(async () => undefined);
    const r = new PresenceReporter(send, doc, win);
    r.attach();
    expect(send).toHaveBeenLastCalledWith(r.clientId, true);
    (doc as { visibilityState: string }).visibilityState = 'hidden';
    doc.dispatchEvent(new Event('visibilitychange'));
    expect(send).toHaveBeenLastCalledWith(r.clientId, false);
    (doc as { visibilityState: string }).visibilityState = 'visible';
    doc.dispatchEvent(new Event('visibilitychange'));
    expect(send).toHaveBeenLastCalledWith(r.clientId, true);
    win.dispatchEvent(new Event('pagehide'));
    expect(send).toHaveBeenLastCalledWith(r.clientId, false);
    r.detach();
    expect(send).toHaveBeenCalledTimes(4);
    doc.dispatchEvent(new Event('visibilitychange'));
    expect(send).toHaveBeenCalledTimes(4);
  });

  it('CHAT-PHONE-10: the same state twice is sent once, and a failed send is harmless', async () => {
    const { doc, win } = fakeDoc('hidden');
    const send = vi.fn(async () => {
      throw new Error('offline');
    });
    const r = new PresenceReporter(send, doc, win);
    r.attach();
    doc.dispatchEvent(new Event('visibilitychange'));
    await Promise.resolve();
    expect(send).toHaveBeenCalledTimes(1);
    expect(r.clientId).toMatch(/^[A-Za-z0-9_-]{8,64}$/);
    r.detach();
  });
});
