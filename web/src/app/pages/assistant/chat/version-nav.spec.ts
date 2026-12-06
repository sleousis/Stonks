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

  it('CHAT-MSG-5: regenerated answers keep every version, named "Version 2 of 3"', () => {
    const { el } = mount({
      messageId: 21,
      index: 2,
      count: 3,
      siblingIds: [20, 21, 22],
      changedData: [false, false, false],
    });
    expect(el.querySelector('nav')?.getAttribute('aria-label')).toBe('Version 2 of 3');
    expect(el.querySelector('.pos')?.textContent).toBe('2/3');
  });

  it('CHAT-QUEUE-15: switching is disabled while a turn runs; one version shows nothing', () => {
    const { el } = mount(two, true);
    expect(
      Array.from(el.querySelectorAll('button')).every((b) => (b as HTMLButtonElement).disabled),
    ).toBe(true);
    expect(
      mount({ ...two, count: 1, index: 1, siblingIds: [11] }).el.querySelector('nav'),
    ).toBeNull();
  });
});
