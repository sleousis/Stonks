import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';

import { DataTable, type TableColumn } from './data-table';

interface Row {
  id: string;
  n: number;
  kind: string;
}

const ROWS: Row[] = Array.from({ length: 30 }, (_, i) => ({
  id: `r${String(i).padStart(2, '0')}`,
  n: i,
  kind: i % 2 ? 'odd' : 'even',
}));

@Component({
  imports: [DataTable],
  template: `<app-data-table
    caption="Rows"
    urlKey="rows"
    [rows]="rows"
    [columns]="columns"
    [rowKey]="key"
    [pageSize]="10"
    [initialSort]="{ key: 'id', dir: 'asc' }"
  />`,
})
class Host {
  readonly rows = ROWS;
  readonly key = (r: Row) => r.id;
  readonly columns: TableColumn<Row>[] = [
    { key: 'id', label: 'Id' },
    { key: 'n', label: 'N', format: 'number' },
    { key: 'kind', label: 'Kind', facet: true },
  ];
}

describe('A table in the address (REQ-UX-NAV-12)', () => {
  async function open(url: string) {
    TestBed.configureTestingModule({
      providers: [provideRouter([{ path: 'list', component: Host }])],
    });
    const harness = await RouterTestingHarness.create(url);
    const el = harness.routeNativeElement as HTMLElement;
    const settle = async () => {
      harness.detectChanges();
      await harness.fixture.whenStable();
      harness.detectChanges();
    };
    await settle();
    const button = (text: string) =>
      [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!;
    const first = () => el.querySelector('tbody tr td')?.textContent?.trim();
    return { el, settle, button, first, router: TestBed.inject(Router) };
  }

  it('writes the sort and the page, and leaves the first view clean', async () => {
    const { button, settle, router, first } = await open('/list?tab=a');
    expect(router.url).toBe('/list?tab=a');
    button('N').click();
    await settle();
    button('Next').click();
    await settle();
    expect(router.url).toBe('/list?tab=a&rows-sort=n.desc&rows-page=2');
    expect(first()).toBe('r19');
  });

  it('opens the same view from a copied link', async () => {
    const { el, first, router } = await open('/list?rows-sort=n.desc&rows-page=2&rows-kind=even');
    expect(first()).toBe('r08');
    expect(el.textContent).toContain('11–15 of 15');
    expect(router.url).toBe('/list?rows-sort=n.desc&rows-page=2&rows-kind=even');
  });

  it('ignores a column or a page that is not there', async () => {
    const { first } = await open('/list?rows-sort=nope.desc&rows-page=99');
    expect(first()).toBe('r20');
  });
});
