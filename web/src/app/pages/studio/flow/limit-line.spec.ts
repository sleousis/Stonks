import { TestBed } from '@angular/core/testing';

import { LimitLine, limitFigure, niceStep } from './limit-line';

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

  it('writes a limit with no more decimals than its step', () => {
    expect(limitFigure(10, 2)).toBe('10');
    expect(limitFigure(30.5, 0.5)).toBe('30.5');
    expect(limitFigure(1.25, 0.05)).toBe('1.25');
    expect(limitFigure(1200, 20)).toBe('1,200');
    // A limit typed off the step is never shown rounded.
    expect(limitFigure(10.25, 2)).toBe('10.25');
  });

  it('tints the side of the line that passes, below it for under and above it for over', () => {
    const { fixture, el } = make();
    const side = el.querySelector<SVGRectElement>('rect.side')!;
    const rule = el.querySelector<SVGLineElement>('line.rule')!;
    expect(Number(side.getAttribute('y'))).toBeCloseTo(Number(rule.getAttribute('y1')));
    fixture.componentRef.setInput('row', { path: 'all[0]', reads: 'rsi14', op: '>', limit: 30 });
    fixture.detectChanges();
    expect(Number(side.getAttribute('y'))).toBe(0);
    expect(Number(side.getAttribute('height'))).toBeCloseTo(Number(rule.getAttribute('y1')));
  });

  it('has one sentence for a screen reader, with the limit as it is moved (REQ-FLOW-A11Y-3)', () => {
    const { fixture, el } = make();
    const said = () => el.querySelector('figure > .visually-hidden')!.textContent;
    expect(said()).toContain('RSI was between 20.00 and 50.00, now 45.00, under 30 on 4 days.');
    fixture.componentRef.setInput('limit', 21);
    fixture.detectChanges();
    expect(said()).toContain('under 21 on 1 day.');
  });

  it('has a scale, so the line says how far it can go', () => {
    const { fixture, el } = make();
    const scale = () => [...el.querySelectorAll('.scale span')].map((s) => s.textContent?.trim());
    // Equal decimals, as the step has, so the two ends line up.
    expect(scale()).toEqual(['50.0', '20.0']);
    // Big figures stay short, so the chart keeps its width on a phone.
    fixture.componentRef.setInput('chart', [1_200_000, 61_500_000]);
    fixture.componentRef.setInput('limit', 20_000_000);
    fixture.detectChanges();
    expect(scale()).toEqual(['61.5M', '1.2M']);
    // One value every day is one figure.
    fixture.componentRef.setInput('chart', [5, 5]);
    fixture.componentRef.setInput('limit', 5);
    fixture.detectChanges();
    expect(scale()).toEqual(['5']);
  });

  it('says the condition, how often it passes, and marks the passing days', () => {
    const { el } = make();
    expect(el.querySelector('figcaption')?.textContent?.trim()).toBe('RSI is under 30');
    expect(el.querySelector('.say')?.textContent).toContain('True on 50% of the days shown');
    expect(el.querySelectorAll('rect.pass')).toHaveLength(4);
  });

  it('says candles on a strategy of other candles, and a year only when the chart shows enough', () => {
    const { fixture, el } = make();
    const say = () => el.querySelector('.say')?.textContent?.trim();
    fixture.componentRef.setInput('daily', false);
    fixture.componentRef.setInput('perYear', 8);
    fixture.detectChanges();
    expect(say()).toBe('True on 50% of the candles shown, about 3 times a year.');
    fixture.componentRef.setInput('perYear', null);
    fixture.detectChanges();
    expect(say()).toBe('True on 50% of the candles shown.');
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

  it('does not move once the condition is another one than its chart was drawn for', () => {
    const { el, moves } = make(30, true);
    const handle = el.querySelector<HTMLElement>('[role="slider"]')!;
    expect(handle.getAttribute('aria-disabled')).toBe('true');
    handle.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }));
    expect(moves).toEqual([]);
  });

  it('has a minus and a plus of 44 px and says how many say yes (REQ-FLOW-PHONE-4)', () => {
    const { fixture, el, moves } = make();
    fixture.componentRef.setInput('count', 'Yes for 7 of 20 stocks');
    fixture.detectChanges();
    const [minus, plus] = [...el.querySelectorAll<HTMLButtonElement>('.nudge-btn')];
    expect(minus.getAttribute('aria-label')).toBe('Lower the limit of RSI');
    expect(plus.getAttribute('aria-label')).toBe('Raise the limit of RSI');
    plus.click();
    minus.click();
    expect(moves).toEqual([
      { limit: 30.5, final: false },
      { limit: 29.5, final: false },
    ]);
    expect(el.querySelector('.count')?.textContent).toContain('Yes for 7 of 20 stocks');
    expect(el.querySelector('.nudge-figure')?.textContent?.trim()).toBe('30');
  });

  it('steps the count back while a newer one is on its way, the buttons still in use', () => {
    const { fixture, el, moves } = make();
    fixture.componentRef.setInput('count', 'Yes for 7 of 20 stocks');
    fixture.componentRef.setInput('stale', true);
    fixture.detectChanges();
    expect(el.querySelector('.count')?.classList.contains('stale')).toBe(true);
    const plus = el.querySelectorAll<HTMLButtonElement>('.nudge-btn')[1];
    expect(plus.disabled).toBe(false);
    plus.click();
    expect(moves).toEqual([{ limit: 30.5, final: false }]);
  });

  it('leaves a gap on days without a number, as before a first report', () => {
    const { fixture, el } = make();
    fixture.componentRef.setInput('chart', [null, 25, 20, null, 28, 50]);
    fixture.detectChanges();
    const path = el.querySelector('path.series')?.getAttribute('d') ?? '';
    expect(path.match(/M/g)).toHaveLength(2);
    expect(path.match(/L/g)).toHaveLength(2);
  });

  it('writes a dragged limit without rounding dust', () => {
    const { fixture, el, moves } = make();
    fixture.componentRef.setInput('row', { path: 'all[0]', reads: 'ey', op: '>', limit: 0.05 });
    fixture.componentRef.setInput('chart', [0.01, 0.2, 0.3, 0.08]);
    fixture.detectChanges();
    const plot = el.querySelector<SVGSVGElement>('svg.plot')!;
    const height = Number(plot.getAttribute('viewBox')!.split(' ')[3]);
    plot.getBoundingClientRect = () => ({ top: 0, height }) as DOMRect;
    // A made up event has no pointer to capture.
    plot.setPointerCapture = plot.releasePointerCapture = () => undefined;
    const at = (type: string, clientY: number) =>
      plot.dispatchEvent(new MouseEvent(type, { clientY, bubbles: true }));
    for (let y = 4; y < height - 12; y += 3) {
      at('pointerdown', y);
      at('pointerup', y);
    }
    expect(moves.length).toBeGreaterThan(5);
    for (const m of moves) expect(String(m.limit).length).toBeLessThanOrEqual(6);
  });

  it('keeps the minus and the plus still while the condition is another one', () => {
    const { el, moves } = make(30, true);
    for (const b of el.querySelectorAll<HTMLButtonElement>('.nudge-btn')) {
      expect(b.disabled).toBe(true);
    }
    expect(moves).toEqual([]);
  });
});
