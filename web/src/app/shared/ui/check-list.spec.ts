import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { SessionService } from '../../core/auth/session.service';
import { CheckList, type CheckListItem } from './check-list';

describe('CheckList', () => {
  function render(items: CheckListItem[]) {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: SessionService, useValue: { isAdmin: signal(true) } },
      ],
    });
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

  it('folds the raw error an admin gets under the plain one (REQ-DATA-SURF-14)', () => {
    const el = render([
      { key: 'a', title: 'A', state: 'failed', detail: 'Could not run.', adminDetail: 'OSError x' },
      { key: 'b', title: 'B', state: 'failed', detail: 'Could not run.' },
    ]);
    const folds = [...el.querySelectorAll('app-admin-detail details')];
    expect(folds.map((f) => f.querySelector('.raw')!.textContent)).toEqual(['OSError x']);
    expect(folds[0].hasAttribute('open')).toBe(false);
  });

  it('takes a custom word and tone', () => {
    const el = render([
      { key: 'a', title: 'Risk estimate', state: 'not_run', label: 'Not enough data yet' },
    ]);
    expect(el.textContent).toContain('Not enough data yet');
  });

  it('opens the failures behind a failed check inline (F82)', () => {
    const el = render([
      {
        key: 'f',
        title: 'Recent data update failures',
        state: 'failed',
        failures: [
          { key: '7', when: '26 Sep 06:00', text: 'Daily prices: HTTP 402', link: null },
          { key: '8', when: '26 Sep 07:00', text: 'Splits: timeout', link: '/data' },
        ],
      },
      { key: 'p', title: 'Prices fresh', state: 'passed', failures: [] },
    ]);
    const more = el.querySelector('li details')!;
    expect(more.hasAttribute('open')).toBe(false);
    expect(more.querySelector('summary')!.textContent).toContain('Show the 2 failures');
    const items = [...more.querySelectorAll('li')].map((li) =>
      li.textContent!.replace(/\s+/g, ' ').trim(),
    );
    expect(items).toEqual([
      '26 Sep 06:00, Daily prices: HTTP 402',
      '26 Sep 07:00, Splits: timeout',
    ]);
    expect(more.querySelector('a')!.getAttribute('href')).toBe('/data');
    expect(el.querySelectorAll('details').length).toBe(1);
  });

  it('takes a custom summary for the failures', () => {
    const el = render([
      {
        key: 'f',
        title: 'Recent data update failures',
        state: 'failed',
        failuresLabel: 'Show the failed update',
        failures: [{ key: '7', when: 'now', text: 'x' }],
      },
    ]);
    expect(el.querySelector('summary')!.textContent).toContain('Show the failed update');
  });
});
