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

  it('CHAT-STREAM-2: content that grows before our own scroll lands does not stop the follow', () => {
    // At the end, then a tool row and a widget add 300 px before the scroll
    // event of our own jump arrives: the reader never moved up, so keep following.
    const b = { scrollTop: 1500, scrollHeight: 2000, clientHeight: 500, scrollTo: vi.fn() };
    const f = new FollowScroll(() => b);
    f.onScroll(true);
    b.scrollHeight = 2300;
    f.onScroll(true);
    expect(f.following()).toBe(true);
    expect(f.showJump()).toBe(false);
    f.afterGrow(true);
    expect(b.scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: 2300 }));
  });

  it('CHAT-STREAM-2: a scroll up by the reader stops the follow', () => {
    const b = { scrollTop: 1500, scrollHeight: 2000, clientHeight: 500, scrollTo: vi.fn() };
    const f = new FollowScroll(() => b);
    f.onScroll(true);
    f.noteUserIntent();
    b.scrollTop = 1200;
    f.onScroll(true);
    expect(f.following()).toBe(false);
    expect(f.showJump()).toBe(true);
  });

  it('CHAT-STREAM-2: the answer redrawn at the end of a turn does not leave the reader up the page', () => {
    // The stored answer replaces the live one; for a moment the transcript is
    // short and the browser moves scrollTop up on its own. Nobody scrolled.
    const b = { scrollTop: 452, scrollHeight: 919, clientHeight: 467, scrollTo: vi.fn() };
    const f = new FollowScroll(() => b);
    f.onScroll(false);
    b.scrollTop = 61;
    b.scrollHeight = 819;
    f.onScroll(false);
    expect(f.following()).toBe(true);
    expect(f.showJump()).toBe(false);
    expect(b.scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: 819 }));
  });
  it('CHAT-STREAM-2: new text landing before the scroll event of a reader\'s move up does not pull them back', () => {
    // The reader flicks up; a stream frame lands before the browser fires the
    // scroll event for that move. The frame must not snap back to the end.
    const b = { scrollTop: 1500, scrollHeight: 2000, clientHeight: 500, scrollTo: vi.fn() };
    const f = new FollowScroll(() => b);
    f.onScroll(true);
    f.noteUserIntent();
    b.scrollTop = 0;
    b.scrollHeight = 2100;
    f.afterGrow(true);
    expect(b.scrollTo).not.toHaveBeenCalled();
    expect(f.following()).toBe(false);
    expect(f.showJump()).toBe(true);
    f.onScroll(true);
    expect(f.following()).toBe(false);
    expect(f.showJump()).toBe(true);
  });

  it('CHAT-STREAM-2: without a reader\'s press, new text still follows when scrollTop moved up', () => {
    const b = { scrollTop: 1500, scrollHeight: 2000, clientHeight: 500, scrollTo: vi.fn() };
    const f = new FollowScroll(() => b);
    f.onScroll(true);
    b.scrollTop = 900;
    b.scrollHeight = 2100;
    f.afterGrow(true);
    expect(b.scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: 2100 }));
    expect(f.following()).toBe(true);
  });
});
