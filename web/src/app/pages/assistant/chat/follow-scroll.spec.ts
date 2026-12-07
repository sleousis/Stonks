import { FOLLOW_THRESHOLD_PX, FollowScroll, nearBottom } from './follow-scroll';

function box(top: number) {
  return { scrollTop: top, scrollHeight: 2000, clientHeight: 500, scrollTo: vi.fn() };
}

describe('FollowScroll', () => {
  it('CHAT-STREAM-2: follows only within 60 px of the bottom', () => {
    expect(nearBottom(box(1500 - FOLLOW_THRESHOLD_PX))).toBe(true);
    expect(nearBottom(box(1500 - FOLLOW_THRESHOLD_PX - 1))).toBe(false);
    const b = box(1500);
    const f = new FollowScroll(() => b);
    f.onScroll(true);
    f.afterGrow(true);
    expect(b.scrollTo).toHaveBeenCalled();
  });

  it('CHAT-STREAM-2: scrolled up, new text does not move the reader', () => {
    const b = box(200);
    const f = new FollowScroll(() => b);
    f.onScroll(true);
    f.afterGrow(true);
    expect(b.scrollTo).not.toHaveBeenCalled();
  });

  it('CHAT-STREAM-3: the Jump to latest pill shows while scrolled up in a turn and jumps to the end', () => {
    const b = box(200);
    const f = new FollowScroll(() => b);
    f.onScroll(true);
    expect(f.showJump()).toBe(true);
    f.jump();
    expect(b.scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: 2000 }));
    expect(f.showJump()).toBe(false);
    expect(f.following()).toBe(true);
  });

  it('CHAT-STREAM-3: no pill when no turn runs', () => {
    const f = new FollowScroll(() => box(200));
    f.onScroll(false);
    expect(f.showJump()).toBe(false);
  });
});
