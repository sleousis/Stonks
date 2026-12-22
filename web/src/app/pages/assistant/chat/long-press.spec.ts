import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { LONG_PRESS_MS, LongPress } from './long-press';

@Component({
  imports: [LongPress],
  template: `<p class="target" (appLongPress)="count.set(count() + 1)">Hold me</p>`,
})
class Host {
  readonly count = signal(0);
}

function pointer(type: string, kind: string, x = 10, y = 10): PointerEvent {
  return new PointerEvent(type, { pointerType: kind, clientX: x, clientY: y, bubbles: true });
}

describe('LongPress', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  function mount() {
    const f = TestBed.createComponent(Host);
    f.detectChanges();
    return {
      host: f.componentInstance,
      el: f.nativeElement.querySelector('.target') as HTMLElement,
    };
  }

  it('CHAT-PHONE-8: a finger held still opens the actions', () => {
    const { host, el } = mount();
    el.dispatchEvent(pointer('pointerdown', 'touch'));
    vi.advanceTimersByTime(LONG_PRESS_MS - 1);
    expect(host.count()).toBe(0);
    vi.advanceTimersByTime(1);
    expect(host.count()).toBe(1);
  });

  it('CHAT-PHONE-8: a short tap, a scroll or a lifted finger opens nothing', () => {
    const { host, el } = mount();
    el.dispatchEvent(pointer('pointerdown', 'touch'));
    el.dispatchEvent(pointer('pointerup', 'touch'));
    vi.advanceTimersByTime(LONG_PRESS_MS * 2);
    el.dispatchEvent(pointer('pointerdown', 'touch'));
    el.dispatchEvent(pointer('pointermove', 'touch', 10, 40));
    vi.advanceTimersByTime(LONG_PRESS_MS * 2);
    el.dispatchEvent(pointer('pointerdown', 'touch'));
    el.dispatchEvent(pointer('pointercancel', 'touch'));
    vi.advanceTimersByTime(LONG_PRESS_MS * 2);
    expect(host.count()).toBe(0);
  });

  it('CHAT-PHONE-8: a mouse keeps its own right click and text selection', () => {
    const { host, el } = mount();
    el.dispatchEvent(pointer('pointerdown', 'mouse'));
    vi.advanceTimersByTime(LONG_PRESS_MS * 2);
    const menu = new MouseEvent('contextmenu', { bubbles: true, cancelable: true });
    el.dispatchEvent(menu);
    expect(menu.defaultPrevented).toBe(false);
    expect(host.count()).toBe(0);
  });

  it('CHAT-PHONE-8: the touch context menu Android sends opens the actions once', () => {
    const { host, el } = mount();
    el.dispatchEvent(pointer('pointerdown', 'touch'));
    const menu = new MouseEvent('contextmenu', { bubbles: true, cancelable: true });
    el.dispatchEvent(menu);
    expect(menu.defaultPrevented).toBe(true);
    vi.advanceTimersByTime(LONG_PRESS_MS * 2);
    expect(host.count()).toBe(1);
  });
});
