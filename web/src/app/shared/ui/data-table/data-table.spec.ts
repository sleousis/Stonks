import { TestBed } from '@angular/core/testing';

import { Component, signal } from '@angular/core';

import { DataTable, RowDetail, type TableColumn } from './data-table';
import { auditTable } from './table-audit';

interface Row {
  ticker: string;
  value: number | null;
}

const ROWS: Row[] = [
  { ticker: 'b', value: 2 },
  { ticker: 'a', value: 10 },
  { ticker: 'c', value: null },
];
const COLUMNS: TableColumn<Row>[] = [
  { key: 'ticker', label: 'Ticker', mobile: 'title' },
  { key: 'value', label: 'Value', format: 'money', currency: () => 'USD', tone: true },
];

async function render(inputs: Record<string, unknown>) {
  const fixture = TestBed.createComponent(DataTable<Row>);
  fixture.componentRef.setInput('rows', ROWS);
  fixture.componentRef.setInput('columns', COLUMNS);
  fixture.componentRef.setInput('caption', 'Test table');
  for (const [k, v] of Object.entries(inputs)) fixture.componentRef.setInput(k, v);
  await fixture.whenStable();
  const el: HTMLElement = fixture.nativeElement;
  const firstCells = () =>
    [...el.querySelectorAll('tbody tr')].map((tr) => tr.querySelector('td')?.textContent?.trim());
  return { fixture, el, firstCells };
}

describe('DataTable', () => {
  it('renders formatted cells with labels for the phone card layout', async () => {
    const { el } = await render({});
    const cells = el.querySelectorAll('tbody tr:first-child td');
    // Every row is in US dollars: the header says so once, the cells drop it.
    expect(cells[1].textContent?.trim()).toBe('+2.00');
    expect(cells[1].getAttribute('data-label')).toBe('Value (US$)');
    expect(el.querySelectorAll('thead th')[1].textContent).toContain('US$');
    expect(cells[1].classList).toContain('gain');
    expect(cells[0].classList).toContain('cell-title');
    expect(el.querySelector('caption')?.textContent).toContain('Test table');
  });

  it('marks long-text columns to wrap at a readable width', async () => {
    const columns: TableColumn<Row>[] = [
      { key: 'ticker', label: 'Ticker', wrap: true },
      { key: 'value', label: 'Value', format: 'money', currency: () => 'USD' },
    ];
    const { el } = await render({ columns });
    const cells = el.querySelectorAll('tbody tr:first-child td');
    expect(cells[0].classList).toContain('wrap');
    expect(cells[1].classList).not.toContain('wrap');
  });

  it('shows a column through its own display text but sorts on the value', async () => {
    const columns: TableColumn<Row>[] = [
      { key: 'ticker', label: 'Ticker' },
      {
        key: 'value',
        label: 'Value',
        format: 'number',
        display: (r) => `${r.value} units`,
      },
    ];
    const { fixture, el } = await render({ columns });
    const valueCells = () =>
      [...el.querySelectorAll('tbody tr')].map((tr) =>
        tr.querySelectorAll('td')[1].textContent?.trim(),
      );
    // An empty cell is the dash, read out as Not available (F115).
    expect(valueCells()).toEqual(['2 units', '10 units', '–Not available']);
    el.querySelectorAll<HTMLButtonElement>('th button')[1].click();
    await fixture.whenStable();
    // Numbers sort high first: 10 before 2, not "2 units" before "10 units".
    expect(valueCells()[0]).toBe('10 units');
  });

  it('names its scroll region apart from the panel heading it repeats (A11Y-2)', async () => {
    const { el } = await render({ caption: 'Stored universes' });
    const region = el.querySelector('[role="region"]');
    expect(region?.getAttribute('aria-label')).toBe('Stored universes, scrollable table');
  });

  it('sorts on header click and exposes aria-sort', async () => {
    const { fixture, el, firstCells } = await render({});
    const [tickerBtn, valueBtn] = el.querySelectorAll<HTMLButtonElement>('th button');

    tickerBtn.click();
    await fixture.whenStable();
    expect(firstCells()).toEqual(['a', 'b', 'c']);
    expect(el.querySelector('th')?.getAttribute('aria-sort')).toBe('ascending');

    tickerBtn.click();
    await fixture.whenStable();
    expect(firstCells()).toEqual(['c', 'b', 'a']);

    // Numbers start high-to-low; missing values go last either way.
    valueBtn.click();
    await fixture.whenStable();
    expect(firstCells()).toEqual(['a', 'b', 'c']);
    valueBtn.click();
    await fixture.whenStable();
    expect(firstCells()).toEqual(['b', 'a', 'c']);
  });

  it('puts missing values last on an ascending first sort (Not scheduled after the next run)', async () => {
    const { firstCells } = await render({ initialSort: { key: 'value', dir: 'asc' } });
    expect(firstCells()).toEqual(['b', 'a', 'c']);
  });

  it('paginates client-side', async () => {
    const { fixture, el, firstCells } = await render({ pageSize: 2 });
    expect(firstCells()).toEqual(['b', 'a']);
    expect(el.textContent).toContain('1–2 of 3');
    const next = [...el.querySelectorAll<HTMLButtonElement>('.pager button')].find(
      (b) => b.textContent?.trim() === 'Next',
    )!;
    next.click();
    await fixture.whenStable();
    expect(firstCells()).toEqual(['c']);
    expect(next.disabled).toBe(true);
  });

  it('emits page requests in server mode', async () => {
    const { fixture, el } = await render({ pageSize: 2, total: 7 });
    const pages: unknown[] = [];
    fixture.componentInstance.pageChange.subscribe((p) => pages.push(p));
    expect(el.textContent).toContain('1–2 of 7');
    [...el.querySelectorAll<HTMLButtonElement>('.pager button')]
      .find((b) => b.textContent?.trim() === 'Next')!
      .click();
    await fixture.whenStable();
    expect(pages).toEqual([{ offset: 2, limit: 2 }]);
  });

  it('server mode shows the page given by the offset input', async () => {
    // A page re-creates the table after each load: the offset keeps the pager right.
    const { fixture, el } = await render({ pageSize: 2, total: 7, offset: 4 });
    const pages: unknown[] = [];
    fixture.componentInstance.pageChange.subscribe((p) => pages.push(p));
    expect(el.textContent).toContain('5–6 of 7');
    const button = (text: string) =>
      [...el.querySelectorAll<HTMLButtonElement>('.pager button')].find(
        (b) => b.textContent?.trim() === text,
      )!;
    expect(button('Previous').disabled).toBe(false);
    button('Next').click();
    await fixture.whenStable();
    expect(pages).toEqual([{ offset: 6, limit: 2 }]);

    fixture.componentRef.setInput('offset', 6);
    await fixture.whenStable();
    expect(el.textContent).toContain('7–7 of 7');
    expect(button('Next').disabled).toBe(true);
  });

  it('server mode headers are not sort buttons and rows keep the API order', async () => {
    const { el, firstCells } = await render({
      pageSize: 2,
      total: 7,
      initialSort: { key: 'ticker', dir: 'asc' },
    });
    expect(el.querySelectorAll('th button.sort').length).toBe(0);
    expect(el.querySelector('th')?.getAttribute('aria-sort')).toBeNull();
    expect(firstCells()).toEqual(['b', 'a', 'c']);
  });

  it('keeps rows on screen and shows a progress bar while busy', async () => {
    const { fixture, el } = await render({ busy: true });
    expect(el.querySelector('.busy-bar')).not.toBeNull();
    expect(el.querySelector('.table-wrap')?.getAttribute('aria-busy')).toBe('true');
    expect(el.querySelectorAll('tbody tr').length).toBe(3);
    fixture.componentRef.setInput('busy', false);
    await fixture.whenStable();
    expect(el.querySelector('.busy-bar')).toBeNull();
  });

  it('shows the empty message', async () => {
    const { el } = await render({ rows: [], emptyMessage: 'Nothing here.' });
    expect(el.querySelector('app-empty-state')?.textContent).toContain('Nothing here.');
    expect(el.textContent).not.toContain('No rows to show.');
  });

  it('shows the empty title, reason and action', async () => {
    const { fixture, el } = await render({
      rows: [],
      empty: { title: 'No runs yet', message: 'They run on the schedule.', action: 'Run now' },
    });
    const actions: unknown[] = [];
    fixture.componentInstance.emptyAction.subscribe(() => actions.push(1));
    expect(el.textContent).toContain('No runs yet');
    expect(el.textContent).toContain('They run on the schedule.');
    el.querySelector<HTMLButtonElement>('app-empty-state button')!.click();
    expect(actions).toHaveLength(1);
  });

  it('shows skeleton rows while the first load runs', async () => {
    const { el } = await render({ rows: [], loading: true });
    expect(el.querySelectorAll('tr.skeleton').length).toBeGreaterThan(0);
    expect(el.textContent).toContain('Loading Test table');
    expect(el.querySelector('app-empty-state')).toBeNull();
  });

  it('shows the error band with Try again', async () => {
    const { fixture, el } = await render({ rows: [], error: new Error('boom') });
    const retries: unknown[] = [];
    fixture.componentInstance.retry.subscribe(() => retries.push(1));
    const button = el.querySelector<HTMLButtonElement>('app-error-state button')!;
    expect(button.textContent).toContain('Try again');
    button.click();
    expect(retries).toHaveLength(1);
  });

  it('says what it sorted by', async () => {
    const { fixture, el } = await render({});
    el.querySelectorAll<HTMLButtonElement>('th button')[1].click();
    await fixture.whenStable();
    expect(el.querySelector('[aria-live]')?.textContent).toContain('Sorted by Value, high to low');
  });

  it('keeps the pinned row first whatever the sort', async () => {
    const { firstCells } = await render({
      rowKey: (r: Row) => r.ticker,
      pinned: 'c',
      initialSort: { key: 'ticker', dir: 'asc' },
    });
    expect(firstCells()).toEqual(['c', 'a', 'b']);
  });
  it('stays on its page when a refresh brings the same rows again', async () => {
    // Pages with autoRefresh() reload every minute: a trader on page 2 stays there.
    const { fixture, el, firstCells } = await render({ pageSize: 2 });
    const next = () =>
      [...el.querySelectorAll<HTMLButtonElement>('.pager button')].find(
        (b) => b.textContent?.trim() === 'Next',
      )!;
    next().click();
    await fixture.whenStable();
    expect(firstCells()).toEqual(['c']);
    fixture.componentRef.setInput(
      'rows',
      ROWS.map((r) => ({ ...r })),
    );
    await fixture.whenStable();
    expect(firstCells()).toEqual(['c']);
  });

  it('goes back to page one when different rows arrive', async () => {
    const { fixture, el, firstCells } = await render({ pageSize: 2 });
    [...el.querySelectorAll<HTMLButtonElement>('.pager button')]
      .find((b) => b.textContent?.trim() === 'Next')!
      .click();
    await fixture.whenStable();
    fixture.componentRef.setInput('rows', [...ROWS, { ticker: 'd', value: 1 }]);
    await fixture.whenStable();
    expect(firstCells()).toEqual(['b', 'a']);
  });
});

interface Run {
  name: string;
  interval: string;
  orders: number;
  note: string | null;
  error: string | null;
  status: string;
}

const RUNS: Run[] = [
  { name: 'Apple', interval: 'Daily', orders: 0, note: null, error: 'Timed out', status: 'done' },
  { name: 'Microsoft', interval: 'Daily', orders: 0, note: null, error: null, status: 'failed' },
  { name: 'Nvidia', interval: 'Daily', orders: 0, note: null, error: null, status: 'done' },
];
const RUN_COLS: TableColumn<Run>[] = [
  { key: 'name', label: 'Name', mobile: 'title' },
  { key: 'status', label: 'Status', format: 'status', facet: true },
  { key: 'interval', label: 'Interval' },
  { key: 'orders', label: 'Orders', format: 'integer', measure: true },
  { key: 'note', label: 'Note' },
  { key: 'error', label: 'Error', priority: 3, group: 'Problem' },
];

async function renderRuns(inputs: Record<string, unknown> = {}) {
  const fixture = TestBed.createComponent(DataTable<Run>);
  fixture.componentRef.setInput('rows', RUNS);
  fixture.componentRef.setInput('columns', RUN_COLS);
  fixture.componentRef.setInput('caption', 'Runs');
  for (const [k, v] of Object.entries(inputs)) fixture.componentRef.setInput(k, v);
  await fixture.whenStable();
  const el: HTMLElement = fixture.nativeElement;
  const headers = () => [...el.querySelectorAll('thead th')].map((th) => th.textContent?.trim());
  return { fixture, el, headers };
}

describe('DataTable, the shape of the rows', () => {
  it('shows a column that is the same in every row once, above the table', async () => {
    const { el, headers } = await renderRuns();
    expect(el.querySelector('.same')?.textContent).toContain('Same for every row');
    expect(el.querySelector('.same')?.textContent).toContain('Interval');
    expect(el.querySelector('.same')?.textContent).toContain('Daily');
    expect(headers().join('|')).not.toContain('Interval');
    // An empty column goes without mention.
    expect(headers().join('|')).not.toContain('Note');
    expect(el.querySelector('.same')?.textContent).not.toContain('Note');
  });

  it('hides the measures and says why when every one is zero', async () => {
    const { el, headers } = await renderRuns({ zeroNote: 'Nothing has run yet.' });
    expect(el.querySelector('.zero-note')?.textContent).toContain('Nothing has run yet.');
    expect(headers().join('|')).not.toContain('Orders');
  });

  it('keeps a priority 3 column for the row detail and opens one row at a time', async () => {
    const { fixture, el, headers } = await renderRuns();
    expect(headers().join('|')).not.toContain('Error');
    const toggles = () => [...el.querySelectorAll<HTMLButtonElement>('button.row-toggle')];
    expect(toggles()[0].getAttribute('aria-label')).toBe('Details for Apple');
    expect(toggles()[0].getAttribute('aria-expanded')).toBe('false');
    toggles()[0].click();
    await fixture.whenStable();
    expect(toggles()[0].getAttribute('aria-expanded')).toBe('true');
    const detail = el.querySelector('tr.detail-row');
    expect(detail?.id).toBe(toggles()[0].getAttribute('aria-controls'));
    expect(detail?.textContent).toContain('Timed out');
    expect(detail?.textContent).toContain('Problem');
    // The hoisted value is still in the row's detail.
    expect(detail?.textContent).toContain('Daily');

    toggles()[1].click();
    await fixture.whenStable();
    expect(el.querySelectorAll('tr.detail-row').length).toBe(1);
    expect(toggles()[0].getAttribute('aria-expanded')).toBe('false');

    el.querySelector('tr.detail-row')!.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }),
    );
    await fixture.whenStable();
    expect(el.querySelectorAll('tr.detail-row').length).toBe(0);
    expect(document.activeElement).toBe(toggles()[1]);
  });

  it('shows the status as a vocabulary word and offers it as a filter', async () => {
    const { fixture, el } = await renderRuns();
    expect(el.querySelector('tbody app-status-pill')?.textContent).toContain('Done');
    const pills = [...el.querySelectorAll<HTMLButtonElement>('.filter-pill')];
    expect(pills.map((p) => p.textContent?.replace(/\s+/g, ' ').trim())).toEqual([
      'All',
      'Done 2',
      'Failed 1',
    ]);
    pills[2].click();
    await fixture.whenStable();
    expect(el.querySelectorAll('tbody tr').length).toBe(1);
    expect(el.querySelector('.shown')?.textContent).toContain('Showing 1 of 3');
  });

  it('filters long lists by text and offers Clear filters when nothing matches', async () => {
    const rows = Array.from({ length: 25 }, (_, i) => ({ ticker: `T${i}`, value: i }));
    const { fixture, el } = await render({ rows, pageSize: 0 });
    const search = el.querySelector<HTMLInputElement>('input[type="search"]')!;
    search.value = 'T2';
    search.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    // T2 and T20 to T24.
    expect(el.querySelectorAll('tbody tr').length).toBe(6);
    search.value = 'zzz';
    search.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    expect(el.querySelector('.empty-row')?.textContent).toContain('Nothing matches "zzz"');
    el.querySelector<HTMLButtonElement>('.empty-row button')!.click();
    await fixture.whenStable();
    expect(el.querySelectorAll('tbody tr').length).toBe(25);
  });

  it('passes the table audit', async () => {
    const { el } = await renderRuns();
    expect(auditTable(el)).toEqual([]);
  });

  it('keeps the hidden measures out of the Same for every row line', async () => {
    const { el } = await renderRuns({ zeroNote: 'Nothing has run yet.' });
    expect(el.querySelector('.same')?.textContent ?? '').not.toContain('Orders');
  });

  it('names each Details button for its own row, even when titles repeat', async () => {
    const rows = RUNS.map((r) => ({ ...r, name: 'Apple' }));
    const { el } = await renderRuns({ rows });
    const names = [...el.querySelectorAll('button.row-toggle')].map((b) =>
      b.getAttribute('aria-label'),
    );
    expect(new Set(names).size).toBe(3);
    expect(names[0]).toContain('Details for Apple');
    expect(auditTable(el)).toEqual([]);
  });

  it('points aria-controls at the detail only while it is open', async () => {
    const { fixture, el } = await renderRuns();
    const toggle = el.querySelector<HTMLButtonElement>('button.row-toggle')!;
    expect(toggle.hasAttribute('aria-controls')).toBe(false);
    toggle.click();
    await fixture.whenStable();
    expect(toggle.getAttribute('aria-controls')).toBe(el.querySelector('tr.detail-row')?.id);
  });

  it('keeps a row open when Escape clears the filter field', async () => {
    const rows = Array.from({ length: 25 }, (_, i) => ({
      ...RUNS[0],
      name: `Run ${i}`,
      orders: i,
      error: `Error ${i}`,
    }));
    const { fixture, el } = await renderRuns({ rows, pageSize: 0 });
    // Nothing is filtered: the section title counts the list, not the toolbar.
    expect(el.querySelector('.shown')?.textContent?.trim()).toBe('');
    el.querySelector<HTMLButtonElement>('button.row-toggle')!.click();
    await fixture.whenStable();
    const search = el.querySelector<HTMLInputElement>('input[type="search"]')!;
    search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await fixture.whenStable();
    expect(el.querySelectorAll('tr.detail-row').length).toBe(1);
  });
});

@Component({
  imports: [DataTable, RowDetail],
  template: `
    <app-data-table caption="Runs" [rows]="rows()" [columns]="cols">
      <ng-template appRowDetail [appRowDetailOf]="rows()" let-row>
        <p class="mine">All about {{ row.name }}</p>
      </ng-template>
    </app-data-table>
  `,
})
class WithDetail {
  readonly rows = signal(RUNS);
  readonly cols = RUN_COLS.filter((c) => c.priority !== 3);
}

describe('DataTable, a row detail template', () => {
  it('shows the page template in the detail band', async () => {
    const fixture = TestBed.createComponent(WithDetail);
    await fixture.whenStable();
    const el: HTMLElement = fixture.nativeElement;
    el.querySelector<HTMLButtonElement>('button.row-toggle')!.click();
    await fixture.whenStable();
    expect(el.querySelector('tr.detail-row .mine')?.textContent).toBe('All about Apple');
  });
});

describe('auditTable', () => {
  it('names a long cell, a constant column and a default empty message', () => {
    const host = document.createElement('div');
    host.innerHTML = `<table><caption>T</caption><thead><tr><th>A</th><th></th></tr></thead>
      <tbody>${['x', 'y', 'z']
        .map((v) => `<tr><td>${v}</td><td><a>View run</a></td></tr>`)
        .join('')}<tr><td>${'w'.repeat(90)}</td><td><a>View run</a></td></tr></tbody></table>`;
    const problems = auditTable(host);
    expect(problems.some((p) => p.includes('header 2 has no text'))).toBe(true);
    expect(problems.some((p) => p.includes('90 characters'))).toBe(true);
    expect(problems.some((p) => p.includes('same action "View run"'))).toBe(true);
  });
});

describe('DataTable with a long list (REQ-UX-PAGE-13)', () => {
  it('opens 10 000 rows in under 2 s, draws one page and states the total', async () => {
    const rows: Row[] = Array.from({ length: 10_000 }, (_, i) => ({
      ticker: `T${String(i).padStart(5, '0')}`,
      value: i,
    }));
    const started = performance.now();
    const { fixture, el } = await render({ rows });
    expect(performance.now() - started).toBeLessThan(2000);
    expect(el.querySelectorAll('tbody tr').length).toBe(20);
    expect(el.querySelector('.pager .range')?.textContent).toContain('1–20 of 10000');

    // Sorting all 10 000 and paging stay quick too: input is never held up.
    const sortStarted = performance.now();
    el.querySelector<HTMLButtonElement>('thead th button')!.click();
    await fixture.whenStable();
    const next = [...el.querySelectorAll<HTMLButtonElement>('.pager button')].at(-1)!;
    next.click();
    await fixture.whenStable();
    expect(performance.now() - sortStarted).toBeLessThan(2000);
    expect(el.querySelector('.pager .range')?.textContent).toContain('21–40 of 10000');
    expect(el.querySelectorAll('tbody tr').length).toBe(20);
  });
});

