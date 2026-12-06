import { TestBed } from '@angular/core/testing';

import { ContextMeter } from './context-meter';
import { COPY } from './copy';

function render(percent: number) {
  const fixture = TestBed.createComponent(ContextMeter);
  fixture.componentRef.setInput('percent', percent);
  fixture.detectChanges();
  return { fixture, el: fixture.nativeElement as HTMLElement };
}

describe('ContextMeter', () => {
  it('CHAT-A11Y-19: shows the value as text and is named "Context 62% used"', () => {
    const { el } = render(62.4);
    const label = el.querySelector('.label')!;
    expect(label.textContent).toBe('Context 62%');
    expect(label.getAttribute('aria-label')).toBe('Context 62% used');
  });

  it('CHAT-MEM-5: below 50% it is plain and offers nothing', () => {
    const { el } = render(30);
    expect(el.querySelector('.meter')?.getAttribute('data-level')).toBe('ok');
    expect(el.textContent).not.toContain(COPY['C-MEM-1-BUTTON']);
  });

  it('CHAT-MEM-5: from 50% it turns amber and offers Summarize and continue', () => {
    const { el, fixture } = render(50);
    expect(el.querySelector('.meter')?.getAttribute('data-level')).toBe('warn');
    let asked = false;
    fixture.componentInstance.summarize.subscribe(() => (asked = true));
    const btn = [...el.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === COPY['C-MEM-1-BUTTON'],
    )!;
    btn.click();
    expect(asked).toBe(true);
    expect(el.textContent).toContain(COPY['C-MEM-1']);
  });

  it('CHAT-A11Y-17: the high step changes shape, not only colour', () => {
    const { el } = render(85);
    expect(el.querySelector('.meter')?.getAttribute('data-level')).toBe('high');
  });

  it('clamps odd values', () => {
    expect(render(140).el.querySelector('.label')?.textContent).toBe('Context 100%');
  });
});
