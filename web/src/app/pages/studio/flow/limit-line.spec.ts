import { TestBed } from '@angular/core/testing';

import { LimitLine, niceStep } from './limit-line';

describe('LimitLine (REQ-FLOW-LIVE-12)', () => {
  function make(limit = 30, locked = false) {
    const fixture = TestBed.createComponent(LimitLine);
    fixture.componentRef.setInput('row', { path: 'all[0]', reads: 'rsi14', op: '<', limit });
    fixture.componentRef.setInput('chart', [40, 25, 20, 35, 28, 50, 29, 45]);
    fixture.componentRef.setInput('reads', 'RSI');
    fixture.componentRef.setInput('locked', locked);
    const moves: { limit: number; final: boolean }[] = [];
    fixture.componentInstance.moved.subscribe((m) => moves.push(m));
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement, moves };
  }

  it('picks a step that reads well', () => {
    expect(niceStep(30)).toBe(0.5);
    expect(niceStep(400)).toBe(10);
    expect(niceStep(0)).toBe(1);
  });

  it('says the condition, how often it passes, and marks the passing days', () => {
    const { el } = make();
    expect(el.querySelector('figcaption')?.textContent).toContain('RSI is under 30.00');
    expect(el.querySelector('.say')?.textContent).toContain('True on 50% of the days shown');
    expect(el.querySelectorAll('rect.pass')).toHaveLength(4);
  });

  it('moves with the arrow keys and Page Up, as a slider', () => {
    const { el, moves } = make();
    const handle = el.querySelector<HTMLElement>('[role="slider"]')!;
    expect(handle.getAttribute('aria-valuenow')).toBe('30');
    handle.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }));
    handle.dispatchEvent(new KeyboardEvent('keydown', { key: 'PageDown', bubbles: true }));
    expect(moves).toEqual([
      { limit: 30.5, final: false },
      { limit: 25, final: false },
    ]);
  });

  it('does not move while the values are older than the flow', () => {
    const { el, moves } = make(30, true);
    const handle = el.querySelector<HTMLElement>('[role="slider"]')!;
    expect(handle.getAttribute('aria-disabled')).toBe('true');
    handle.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }));
    expect(moves).toEqual([]);
  });
});
