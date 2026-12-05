import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { CheckList, type CheckListItem } from './check-list';

describe('CheckList', () => {
  function render(items: CheckListItem[]) {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(CheckList);
    fixture.componentRef.setInput('items', items);
    fixture.componentRef.setInput('label', 'System checks');
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('shows the title before the pill, with the three state words', () => {
    const el = render([
      { key: 'a', title: 'Prices fresh', state: 'passed' },
      { key: 'b', title: 'Price check', state: 'not_run' },
      {
        key: 'c',
        title: 'Stuck runs',
        state: 'failed',
        detail: '1 open',
        action: { label: 'Open runs', link: '/orders/ticks' },
      },
    ]);
    expect(el.querySelector('ul')!.getAttribute('aria-label')).toBe('System checks');
    const rows = [...el.querySelectorAll('li')];
    expect(
      rows.map((r) => r.querySelector('.head')!.textContent!.replace(/\s+/g, ' ').trim()),
    ).toEqual(['Prices fresh Passed', 'Price check Not run yet', 'Stuck runs Failed']);
    // Only a failed check shows its way forward.
    expect(rows[2].querySelector('a')!.getAttribute('href')).toBe('/orders/ticks');
    expect(rows[0].querySelector('a')).toBeNull();
  });

  it('takes a custom word and tone', () => {
    const el = render([
      { key: 'a', title: 'Risk estimate', state: 'not_run', label: 'Not enough data yet' },
    ]);
    expect(el.textContent).toContain('Not enough data yet');
  });
});
