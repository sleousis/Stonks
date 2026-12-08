import { TestBed } from '@angular/core/testing';

import type { MdCell } from './markdown-renderer';
import { MdTable, toCsv, toTsv, unformattedNumber } from './md-table';

const c = (text: string): MdCell => ({ html: text, text });
const HEAD = [c('Ticker'), c('Value')];
const ROWS = [
  [c('MSFT.US'), c('2,000.00')],
  [c('AAPL.US'), c('1,234.50')],
];

function render(sortable = true) {
  const fixture = TestBed.createComponent(MdTable);
  fixture.componentRef.setInput('head', HEAD);
  fixture.componentRef.setInput('rows', ROWS);
  fixture.componentRef.setInput('sortable', sortable);
  fixture.detectChanges();
  return { fixture, el: fixture.nativeElement as HTMLElement };
}

describe('MdTable', () => {
  it('CHAT-A11Y-22: uses real th with scope for headers and row headers', () => {
    const { el } = render();
    expect(el.querySelectorAll('thead th[scope="col"]').length).toBe(2);
    expect(el.querySelectorAll('tbody th[scope="row"]').length).toBe(2);
  });

  it('CHAT-A11Y-9, CHAT-PHONE-2: scrolls inside a focusable, labelled region', () => {
    const { el } = render();
    const region = el.querySelector('.scroll')!;
    expect(region.getAttribute('role')).toBe('region');
    expect(region.getAttribute('tabindex')).toBe('0');
    expect(region.getAttribute('aria-label')).toContain('Ticker');
  });

  it('CHAT-PHONE-5: every cell carries its header for the stacked phone layout', () => {
    const { el } = render();
    expect(el.querySelector('td')!.getAttribute('data-label')).toBe('Value');
  });

  it('CHAT-GENUI-4: figures are tabular and sortable on desktop', () => {
    const { fixture, el } = render();
    expect(el.querySelector('td')!.classList).toContain('num');
    el.querySelectorAll<HTMLButtonElement>('thead button')[1].click();
    fixture.detectChanges();
    expect(el.querySelector('tbody th')!.textContent).toContain('AAPL.US');
    expect(el.querySelectorAll('thead th')[1].getAttribute('aria-sort')).toBe('ascending');
  });

  it('CHAT-GENUI-4: no sort buttons on touch', () => {
    const { el } = render(false);
    expect(el.querySelector('thead button')).toBeNull();
  });

  it('CHAT-MSG-13: Copy as TSV uses unformatted numbers', async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    const { fixture, el } = render();
    el.querySelector<HTMLButtonElement>('.tools button')!.click();
    await fixture.whenStable();
    expect(writeText).toHaveBeenCalledWith('Ticker\tValue\nMSFT.US\t2000.00\nAAPL.US\t1234.50');
  });

  it('CHAT-MSG-13: CSV export escapes cells that start with =, +, - or @', () => {
    const csv = toCsv(
      [c('a')],
      [[c('=SUM(A1)')], [c('+1+2')], [c('-cmd')], [c('@x')], [c('-12.5')]],
    );
    expect(csv.split('\r\n')).toEqual(['a', `"'=SUM(A1)"`, `"'+1+2"`, `"'-cmd"`, `"'@x"`, '-12.5']);
  });

  it('reads figures out of formatted cells', () => {
    expect(unformattedNumber('1,234.50')).toBe('1234.50');
    expect(unformattedNumber('-3.2%')).toBe('-3.2');
    expect(unformattedNumber('−5')).toBe('-5');
    expect(unformattedNumber('12 USD')).toBe('12');
    expect(unformattedNumber('AAPL.US')).toBeNull();
    expect(toTsv([c('a')], [[c('x\ty')]])).toBe('a\nx y');
  });
});
