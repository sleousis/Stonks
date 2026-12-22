import { TestBed } from '@angular/core/testing';

import type { VersionInfo } from './chat-state';
import { VersionNav } from './version-nav';

function mount(info: VersionInfo, disabled = false) {
  const f = TestBed.createComponent(VersionNav);
  f.componentRef.setInput('info', info);
  f.componentRef.setInput('disabled', disabled);
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement };
}

const two: VersionInfo = {
  messageId: 11,
  index: 2,
  count: 2,
  siblingIds: [10, 11],
  changedData: [false, false],
};

describe('VersionNav', () => {
  it('CHAT-QUEUE-6: an edited message shows 2/2 with arrows that switch the branch', () => {
    const { f, el } = mount(two);
    expect(el.querySelector('.pos')?.textContent).toBe('2/2');
    const spy = vi.fn();
    f.componentInstance.switchTo.subscribe(spy);
    const [prev, next] = Array.from(el.querySelectorAll('button'));
    expect((next as HTMLButtonElement).disabled).toBe(true);
    (prev as HTMLButtonElement).click();
    expect(spy).toHaveBeenCalledWith(10);
  });

  it('CHAT-A11Y-21: the arrows are shown without hover and are reached by Tab in reading order', () => {
    const { el } = mount({ ...two, index: 1 });
    const steps = Array.from(el.querySelectorAll<HTMLButtonElement>('button'));
    expect(steps.map((b) => b.dataset['step'])).toEqual(['prev', 'next']);
    for (const b of steps) expect(b.getAttribute('tabindex')).not.toBe('-1');
    const css = Array.from(document.querySelectorAll('style'))
      .map((s) => s.textContent ?? '')
      .join('\n');
    expect(css).not.toMatch(/:hover[^{]*\.nav\b/);
    expect(css).not.toMatch(/\.nav[^{]*\{[^}]*(opacity:\s*0[;\s]|visibility:\s*hidden)/);
  });

  it('CHAT-MSG-5: regenerated answers keep every version, named "Version 2 of 3"', () => {
    const { el } = mount({
      messageId: 21,
      index: 2,
      count: 3,
      siblingIds: [20, 21, 22],
      changedData: [false, false, false],
    });
    const group = el.querySelector('[role="group"]');
    expect(group?.getAttribute('aria-label')).toBe('Version 2 of 3');
    expect(el.querySelector('nav')).toBeNull();
    expect(el.querySelector('.pos')?.textContent).toBe('2/3');
  });

  it('CHAT-QUEUE-15: while a turn runs the arrows stay reachable, say why, and do not switch', () => {
    const { f, el } = mount(two, true);
    const spy = vi.fn();
    const blocked = vi.fn();
    f.componentInstance.switchTo.subscribe(spy);
    f.componentInstance.blocked.subscribe(blocked);
    const prev = el.querySelector('[data-step="prev"]') as HTMLButtonElement;
    expect(prev.disabled).toBe(false);
    expect(prev.getAttribute('aria-disabled')).toBe('true');
    expect(prev.getAttribute('aria-describedby')).toBeTruthy();
    prev.click();
    expect(spy).not.toHaveBeenCalled();
    expect(blocked).toHaveBeenCalled();
    expect(
      mount({ ...two, count: 1, index: 1, siblingIds: [11] }).el.querySelector('[role="group"]'),
    ).toBeNull();
  });

  it('CHAT-A11Y-4: the group names the message it belongs to, so focus can return after a switch', () => {
    const { el } = mount(two);
    expect(el.querySelector('[data-version-of="11"]')).not.toBeNull();
  });
});
