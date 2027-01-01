import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import type { CompanyStatements } from '../../api/generated/types.gen';
import { nextRequest } from '../../../testing/http';
import { CompanyFigures } from './company-figures';
import { statementTable } from './company-figures-view';

const ACCOUNTS: CompanyStatements = {
  ticker: 'UP.US',
  as_of: '2026-12-28',
  statement: 'income_statement',
  frequency: 'A',
  missing: null,
  periods: [
    {
      period_end: '2025-09-30',
      frequency: 'A',
      filing_date: '2025-11-01',
      currency: 'USD',
      values: { revenue: 391_035_000_000, net_income: 93_736_000_000 },
      sources: [
        {
          source: 'sec',
          filing_date: '2025-11-01',
          evidence: 'as_filed',
          lines: ['revenue', 'net_income'],
        },
      ],
      failed_checks: [],
    },
    {
      period_end: '2024-09-30',
      frequency: 'A',
      filing_date: null,
      currency: 'USD',
      values: { revenue: 5_500_000 },
      sources: [{ source: 'vendor', evidence: 'date_assumed', lines: ['revenue'] }],
      failed_checks: ['balance'],
    },
  ],
};

describe('company accounts as a table', () => {
  it('shares one scale, names the currency once and says where figures came from', () => {
    const table = statementTable(ACCOUNTS);
    expect(table.unit).toBe('Amounts in USD millions.');
    expect(table.rows.map((r) => r.line)).toEqual(['revenue', 'net_income']);
    expect(table.rows[0].cells).toEqual(['391,035', '5.5']);
    // a missing line is a dash, never a zero
    expect(table.rows[1].cells[1]).toBe('–');
    expect(table.columns.map((c) => c.source)).toEqual(['Company filing', 'Data provider']);
    expect(table.doubted).toEqual(['2024-09-30']);
    expect(table.undated).toBe(true);
    expect(table.late).toBe(false);
  });

  it('names the currency per period when they differ', () => {
    const [first, second] = ACCOUNTS.periods!;
    const table = statementTable({
      ...ACCOUNTS,
      periods: [first, { ...second, currency: 'EUR' }],
    });
    expect(table.columns.map((c) => c.currency)).toEqual(['USD', 'EUR']);
    expect(table.unit).toBe('Amounts in millions.');
  });
});

describe('CompanyFigures', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => http.verify());

  async function render() {
    const fixture = TestBed.createComponent(CompanyFigures);
    fixture.componentRef.setInput('ticker', 'UP.US');
    fixture.detectChanges();
    return fixture;
  }

  async function answer(
    fixture: Awaited<ReturnType<typeof render>>,
    part: string,
    body: object,
    status = 200,
  ) {
    const found = await nextRequest(http, `/api/market/instruments/UP.US/${part}`);
    found.flush(body, { status, statusText: String(status) });
    await fixture.whenStable();
    fixture.detectChanges();
    return found.request;
  }

  const text = (fixture: { nativeElement: HTMLElement }) =>
    fixture.nativeElement.textContent!.replace(/\s+/g, ' ');

  it('shows the accounts, then loads another view only when it is opened', async () => {
    const fixture = await render();
    await answer(fixture, 'statements', ACCOUNTS);
    expect(text(fixture)).toMatch(/Revenue ?391,035/);
    expect(text(fixture)).toContain('Read these with care');
    const holders = [...fixture.nativeElement.querySelectorAll('[role=tab]')].find(
      (b: Element) => b.textContent!.trim() === 'Holders',
    ) as HTMLElement;
    holders.click();
    fixture.detectChanges();
    await answer(fixture, 'holders', {
      ticker: 'UP.US',
      as_of: '2026-12-28',
      total: 1,
      holders: [{ name: 'Big Fund', kind: 'fund', report_date: '2026-09-30', shares_pct: 7.5 }],
    });
    expect(text(fixture)).toContain('Big Fund');
    expect(text(fixture)).toContain('7.50%');
    // back to a view that is loaded: nothing is fetched again (afterEach)
    (fixture.nativeElement.querySelector('[role=tab]') as HTMLElement).click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(text(fixture)).toMatch(/Revenue ?391,035/);
  });

  it('asks for a past day and says when nothing was known on it', async () => {
    const fixture = await render();
    await answer(fixture, 'statements', ACCOUNTS);
    const input = fixture.nativeElement.querySelector('input[type=date]') as HTMLInputElement;
    input.value = '2020-01-02';
    input.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const asked = await answer(fixture, 'statements', {
      ...ACCOUNTS,
      as_of: '2020-01-02',
      periods: [],
      missing: 'not_known_then',
    });
    expect(asked.urlWithParams).toContain('as_of=2020-01-02');
    expect(text(fixture)).toContain('Nothing was known on');
  });

  it('waits for a whole year and never names a day to come over the figures of now', async () => {
    const fixture = await render();
    await answer(fixture, 'statements', ACCOUNTS);
    const input = fixture.nativeElement.querySelector('input[type=date]') as HTMLInputElement;
    for (const [typed, left] of [
      ['0002-01-02', '0002-01-02'],
      ['2999-01-02', ''],
    ]) {
      input.value = typed;
      input.dispatchEvent(new Event('change'));
      fixture.detectChanges();
      await fixture.whenStable();
      expect(input.value).toBe(left);
    }
    // nothing more was fetched (afterEach)
    expect(text(fixture)).not.toContain('What was known on');
  });

  it('is not there for a coin', async () => {
    const fixture = await render();
    await answer(fixture, 'statements', { ...ACCOUNTS, periods: [], missing: 'not_a_company' });
    expect(fixture.nativeElement.querySelector('section')).toBeNull();
  });

  it('says a failed read failed', async () => {
    const fixture = await render();
    await answer(fixture, 'statements', { title: 'Broken', status: 500 }, 500);
    expect(text(fixture)).toContain('Could not load the company figures');
  });
});
