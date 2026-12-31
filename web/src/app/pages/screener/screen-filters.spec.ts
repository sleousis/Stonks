import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import type { MetricView } from '../../api/models';
import { METRICS } from '../../../testing/screener-fixtures';
import { ScreenFilters } from './screen-filters';
import { type FilterRow, MAX_FILTERS, type ScreenRange, filterRow } from './screen-form';

@Component({
  imports: [ScreenFilters],
  template: `<app-screen-filters
    idPrefix="t"
    [metrics]="metrics"
    [(filters)]="filters"
    [ranges]="ranges()"
  />`,
})
class Host {
  metrics: MetricView[] = METRICS;
  readonly filters = signal<FilterRow[]>([]);
  readonly ranges = signal<ReadonlyMap<string, ScreenRange>>(new Map());
}

describe('ScreenFilters', () => {
  function render() {
    const fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const button = (text: string) =>
      [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!;
    return { fixture, el, button, host: fixture.componentInstance };
  }

  it('adds, edits and removes filter rows through the two-way binding', () => {
    const { fixture, el, button, host } = render();
    expect(el.textContent).toContain('No filters yet');

    button('Add a filter').click();
    fixture.detectChanges();
    expect(host.filters()).toHaveLength(1);
    const select = el.querySelector<HTMLSelectElement>('select[id^="t-f-metric-"]')!;
    // Metrics come grouped by price and fundamentals.
    expect([...select.querySelectorAll('optgroup')].map((g) => g.label)).toEqual([
      'Price',
      'Fundamentals',
    ]);
    select.value = 'dividend_yield';
    select.dispatchEvent(new Event('change'));
    const min = el.querySelector<HTMLInputElement>('input[id^="t-f-min-"]')!;
    min.value = '3';
    min.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(host.filters()[0]).toMatchObject({ metric: 'dividend_yield', min: '3', max: '' });
    expect(el.textContent).toContain('In percent: 8 means 8%.');

    el.querySelector<HTMLButtonElement>('button[aria-label="Remove filter 1"]')!.click();
    fixture.detectChanges();
    expect(host.filters()).toEqual([]);
  });

  it('shows the range among the names the screen starts from (REQ-UNIV-SCR-20)', () => {
    const { fixture, el, host } = render();
    host.filters.set([filterRow('dividend_yield')]);
    fixture.detectChanges();
    expect(el.querySelector('.range')).toBeNull();
    host.ranges.set(
      new Map([['dividend_yield', { metric: 'dividend_yield', min: 0, max: 0.124, count: 480 }]]),
    );
    fixture.detectChanges();
    const range = el.querySelector('.range')!;
    expect(range.textContent).toBe('Lowest 0.0%, highest 12.4%, across 480 names.');
    // Read out with the metric, as part of its description.
    const select = el.querySelector('select')!;
    expect(range.closest(`#${select.getAttribute('aria-describedby')}`)).not.toBeNull();
  });

  it('offers the calendar metrics in their own group (REQ-UNIV-SCR-8)', () => {
    const { fixture, el, host } = render();
    host.filters.set([filterRow('days_to_earnings', '', '7')]);
    fixture.componentInstance.metrics = [
      ...METRICS,
      {
        id: 'days_to_earnings',
        label: 'Days to earnings',
        group: 'calendar',
        unit: 'days',
        description: 'Days to the next report.',
      },
    ];
    fixture.detectChanges();
    const group = el.querySelector<HTMLOptGroupElement>('optgroup[label="Calendar"]')!;
    expect(group.querySelector('option')?.selected).toBe(true);
  });

  it('stops adding at the API limit', () => {
    const { fixture, button, host } = render();
    host.filters.set(Array.from({ length: MAX_FILTERS }, () => filterRow('price', '1')));
    fixture.detectChanges();
    expect(button('Add a filter').disabled).toBe(true);
  });
});
