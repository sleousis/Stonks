import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { PeriodReportView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { formatDate } from '../../core/format/format';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { PrintService } from '../../shared/print.service';
import { nextRequest, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import {
  PeriodReportPage,
  heldPeriods,
  openingPeriod,
  periodKeys,
  periodName,
  reportRows,
} from './period-report.page';

const REPORT: PeriodReportView = {
  portfolio_id: 'pf_1',
  portfolio_name: 'Main',
  period: '2026-03',
  kind: 'month',
  start: '2026-03-01',
  end: '2026-03-31',
  complete: true,
  series: 'paper',
  currency: 'USD',
  first_day: '2026-02-27',
  last_day: '2026-03-31',
  start_value: 10_000,
  end_value: 10_500,
  returns: [
    {
      method: 'TWR',
      value: 0.05,
      start_day: '2026-02-27',
      end_day: '2026-03-31',
      annualized: false,
      label: 'TWR 2026-02-27 to 2026-03-31',
    },
  ],
  benchmark: {
    ticker: 'SPY.US',
    value: 0.02,
    start_day: '2026-02-27',
    end_day: '2026-03-31',
  },
  net_flows: 0,
  realised: 48.5,
  unrealised: null,
  fees: 1,
  dividends: 12,
  largest_drawdown: -0.05,
  drawdown_peak_day: '2026-02-27',
  drawdown_low_day: '2026-03-16',
  prices_as_of: '2026-03-31',
  fx_first_day: '2026-03-02',
  fx_last_day: '2026-03-31',
  fx_missing: ['CHF'],
  notes: ['Figures with CHF amounts are empty until an exchange rate is loaded.'],
};

describe('PeriodReportPage', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    const current = signal(book({ id: 'pf_1', name: 'Main', is_default: true }));
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: PortfolioContextService,
          useValue: {
            selectedId: () => 'pf_1',
            current,
            live: () => false,
            state: () => 'ready',
            noBook: () => false,
            query: () => ({ portfolio_id: 'pf_1' }),
          },
        },
        {
          provide: SessionService,
          useValue: { can: () => true, whyNot: () => null, csrfToken: () => null },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  it('names the periods of each length, the running one first', () => {
    const now = new Date(2026, 1, 10);
    expect(periodKeys('month', now).slice(0, 3)).toEqual(['2026-02', '2026-01', '2025-12']);
    expect(periodKeys('quarter', now).slice(0, 2)).toEqual(['2026-Q1', '2025-Q4']);
    expect(periodKeys('year', now).slice(0, 2)).toEqual(['2026', '2025']);
    expect(periodName('2026-Q1')).toBe('Q1 2026');
    expect(periodName('2026-03')).toContain('2026');
  });

  it('opens on a period the portfolio has values in (U-27)', () => {
    const now = new Date(2026, 11, 30);
    const open = (kind: 'month' | 'quarter' | 'year', first: string | null) =>
      openingPeriod(kind, periodKeys(kind, now), first);
    // Three weeks old: nothing before this month, quarter or year.
    expect(open('month', '2026-12-04')).toBe('2026-12');
    expect(open('quarter', '2026-12-04')).toBe('2026-Q4');
    expect(open('year', '2026-12-04')).toBe('2026');
    // One value on the last day of November is no return yet; two days are.
    expect(open('month', '2026-11-30')).toBe('2026-12');
    expect(open('month', '2026-11-29')).toBe('2026-11');
    expect(open('quarter', '2026-05-02')).toBe('2026-Q3');
    expect(open('year', '2025-06-01')).toBe('2025');
    expect(open('month', null)).toBe('2026-12');
    expect(heldPeriods('month', periodKeys('month', now), '2026-10-31')).toEqual([
      '2026-12',
      '2026-11',
      '2026-10',
    ]);
    expect(heldPeriods('year', periodKeys('year', now), null)).toEqual(['2026']);
  });

  /** The portfolio's first saved value, asked for before the report. */
  async function started(first_day: string | null): Promise<void> {
    (await nextRequest(http, '/api/pnl')).flush({ strategy_id: null, rows: [], first_day });
  }

  it('opens a new portfolio on the running month and offers no month before it', async () => {
    const fixture = TestBed.createComponent(PeriodReportPage);
    fixture.detectChanges();
    const running = periodKeys('month')[0];
    await started(`${running}-01`);
    const first = await nextRequest(http, '/api/insights/period-report');
    expect(first.request.urlWithParams).toContain(`period=${running}`);
    first.flush({ ...REPORT, complete: false });
    await tick(2);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect([...el.querySelectorAll('option')].map((o) => o.value)).toEqual([running]);
    http.verify();
  });

  it('gives every figure the days it covers, and a dash when it is not known', () => {
    const rows = Object.fromEntries(reportRows(REPORT).map((r) => [r.key, r]));
    expect(rows['TWR'].value).toBe('+5.00%');
    expect(rows['TWR'].covers).toBe(
      `TWR, ${formatDate('2026-02-27')} to ${formatDate('2026-03-31')}`,
    );
    expect(rows['MWR']).toMatchObject({ value: '–', covers: 'Cannot be measured' });
    expect(rows['benchmark'].label).toContain('SPY.US');
    expect(rows['realised'].value).toBe('+$48.50');
    expect(rows['unrealised'].value).toBe('–');
    expect(rows['drawdown'].covers).toContain(formatDate('2026-03-16'));
  });

  it('shows the last finished period, prints it and reloads for another length', async () => {
    const print = vi.spyOn(TestBed.inject(PrintService), 'print').mockResolvedValue(undefined);
    const fixture = TestBed.createComponent(PeriodReportPage);
    const el = fixture.nativeElement as HTMLElement;
    fixture.detectChanges();
    await started('2020-01-02');
    const first = await nextRequest(http, '/api/insights/period-report');
    expect(first.request.urlWithParams).toContain(`period=${periodKeys('month')[1]}`);
    first.flush(REPORT);
    await tick(2);
    fixture.detectChanges();
    const text = el.textContent ?? '';
    expect(text).toContain('Paper money, in USD.');
    expect(text).toContain('Exchange rates from');
    expect(text).toContain('empty until an exchange rate is loaded');
    expect(el.querySelector('.print-only')?.textContent).toContain('Not financial or tax advice');
    [...el.querySelectorAll<HTMLButtonElement>('button')]
      .find((b) => b.textContent?.includes('Print'))!
      .click();
    expect(print).toHaveBeenCalledTimes(1);

    [...el.querySelectorAll<HTMLButtonElement>('[role=radio]')]
      .find((b) => b.textContent?.trim() === 'Year')!
      .click();
    fixture.detectChanges();
    const next = await nextRequest(http, '/api/insights/period-report');
    expect(next.request.urlWithParams).toContain(`period=${periodKeys('year')[1]}`);
    next.flush({ ...REPORT, kind: 'year', complete: false });
    await tick(2);
    fixture.detectChanges();
    expect(el.textContent).toContain('still running');
  });

  it('marks a partial report and an old rate, each said once (REQ-BOOKS-ST-2, ST-3)', async () => {
    const fixture = TestBed.createComponent(PeriodReportPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    await started('2020-01-02');
    (await nextRequest(http, '/api/insights/period-report')).flush({
      ...REPORT,
      unpriced: ['AAA.US', 'BBB.US'],
      fx_stale_day: '2026-03-01',
      notes: ["AAA.US, BBB.US: no close in the trade's currency, so left out.", 'Another note.'],
    });
    await tick(5);
    fixture.detectChanges();
    expect(el.querySelector('app-left-out-note')?.textContent).toContain(
      '2 holdings have no price and are left out: AAA.US, BBB.US.',
    );
    expect(el.querySelector('app-stale-note')?.textContent).toContain(
      `As of ${formatDate('2026-03-01')}`,
    );
    const notes = [...el.querySelectorAll('.notes li')].map((n) => n.textContent?.trim());
    expect(notes).toEqual(['Another note.']);
  });
});
