import { FrameBatcher } from './frame-batcher';

function fakeRaf() {
  const queue: (() => void)[] = [];
  return {
    schedule: (cb: () => void) => {
      queue.push(cb);
      return () => queue.splice(queue.indexOf(cb), 1);
    },
    frame: () => queue.splice(0).forEach((cb) => cb()),
    pending: () => queue.length,
  };
}

describe('FrameBatcher', () => {
  it('CHAT-STREAM-1: at most one DOM write per animation frame, nothing lost', () => {
    const raf = fakeRaf();
    const writes: (readonly number[])[] = [];
    const b = new FrameBatcher<number>((items) => writes.push(items), raf.schedule);
    for (let i = 0; i < 50; i++) b.push(i);
    expect(writes.length).toBe(0);
    expect(raf.pending()).toBe(1);
    raf.frame();
    expect(writes.length).toBe(1);
    expect(writes[0].length).toBe(50);
    b.push(50);
    b.push(51);
    raf.frame();
    raf.frame();
    expect(writes.length).toBe(2);
    expect(writes.flat()).toEqual(Array.from({ length: 52 }, (_, i) => i));
  });

  it('flush applies at once and cancels the pending frame', () => {
    const raf = fakeRaf();
    const writes: (readonly string[])[] = [];
    const b = new FrameBatcher<string>((items) => writes.push(items), raf.schedule);
    b.push('a');
    b.flush();
    expect(writes).toEqual([['a']]);
    expect(raf.pending()).toBe(0);
    b.dispose();
    b.push('b');
    b.dispose();
    raf.frame();
    expect(writes.length).toBe(1);
  });
});
