import { TestBed } from '@angular/core/testing';

import type { HistoryCoverage } from '../../api/models';
import { MarketService } from '../../api/market.service';
import { HistoryPanel, shareCell, yearCell } from './history-panel';

const FULL: HistoryCoverage = {
  markets: [
    {
      market: 'US',
      names: 4210,
      first_price_year: 1990,
      delisted_names: 1830,
      first_delisted_year: 2001,
      first_statement_year: 2000,
      first_live_statement_year: 2026,
      first_as_filed_year: null,
    },
  ],
  first_estimate_day: '2026-12-15',
};

async function render(value: HistoryCoverage): Promise<HTMLElement> {
  TestBed.configureTestingModule({
    imports: [HistoryPanel],
    providers: [
      { provide: MarketService, useValue: { historyCoverage: () => Promise.resolve(value) } },
    ],
  });
  const fixture = TestBed.createComponent(HistoryPanel);
  fixture.detectChanges();
  await fixture.whenStable();
  fixture.detectChanges();
  return fixture.nativeElement;
}

describe('HistoryPanel', () => {
  it('shows a dash for a year the lake does not hold', () => {
    expect(yearCell(null)).toBe('–');
    expect(yearCell(2009)).toBe('2009');
  });

  it('lists the first years per market and the first estimate day', async () => {
    const el = await render(FULL);
    const row = el.querySelector('tbody tr')!.textContent!;
    expect(row).toContain('US');
    expect(row).toContain('4,210');
    expect(row).toContain('1990');
    expect(row).toContain('2026');
    expect(el.textContent).toContain('Analyst estimates are kept from');
  });

  it('says when no estimates are kept yet', async () => {
    const el = await render({ ...FULL, first_estimate_day: null });
    expect(el.textContent).toContain('No analyst estimates are kept yet.');
  });

  it('shows the share of delisted US companies matched and loaded per year', async () => {
    expect(shareCell(1, 4)).toBe('25%');
    expect(shareCell(0, 0)).toBe('–');
    const el = await render({
      ...FULL,
      delisted_us: [{ year: 2012, delisted: 4, matched: 3, loaded: 1 }],
    });
    const rows = [...el.querySelectorAll('tbody tr')].map((r) => r.textContent!);
    expect(rows[1]).toContain('2012');
    expect(rows[1]).toContain('75%');
    expect(rows[1]).toContain('25%');
    expect(el.textContent).toContain('matched to their SEC filings');
  });

  it('stays hidden while the lake holds no prices', async () => {
    const el = await render({ markets: [], first_estimate_day: null });
    expect(el.querySelector('section')).toBeNull();
  });
});
