import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { FakeChartEngine, provideFakeChart } from '../../../../testing/fake-chart';
import { tick } from '../../../../testing/http';
import type { FactorTearSheetView } from '../../../api/models';
import { TEARSHEET } from './factor-test-fixtures';
import { FactorTearsheetResult, barsText, bucketLabel } from './tearsheet-result';

describe('FactorTearsheetResult', () => {
  let fixture: ComponentFixture<FactorTearsheetResult>;
  let engine: FakeChartEngine;
  let el: HTMLElement;

  async function render(view: FactorTearSheetView): Promise<void> {
    engine = new FakeChartEngine();
    TestBed.configureTestingModule({
      imports: [FactorTearsheetResult],
      providers: [provideFakeChart(engine)],
    });
    fixture = TestBed.createComponent(FactorTearsheetResult);
    fixture.componentRef.setInput('result', view);
    el = fixture.nativeElement;
    fixture.detectChanges();
    await tick(5);
    fixture.detectChanges();
  }

  function section(title: string): HTMLElement {
    const heading = [...el.querySelectorAll('h3')].find((h) => h.textContent!.trim() === title);
    if (!heading) throw new Error(`no section ${title}`);
    return heading.closest('section')!;
  }

  it('labels buckets and horizons plainly', () => {
    expect(bucketLabel(0, 5)).toBe('Q1 (lowest)');
    expect(bucketLabel(2, 5)).toBe('Q3');
    expect(bucketLabel(4, 5)).toBe('Q5 (highest)');
    expect(barsText(1)).toBe('1 bar');
    expect(barsText(21)).toBe('21 bars');
  });

  it('shows the tiles from the main horizon and the alpha', async () => {
    await render(TEARSHEET);
    const tiles = el.querySelector('.tiles')!.textContent!;
    expect(tiles).toContain('0.042');
    expect(el.querySelector('app-research-only')!.textContent).toContain('Simulated research');
    expect(tiles).toContain('Next 21 bars');
    expect(tiles).toContain('t-stat 2.3');
    expect(tiles).toContain('40');
    expect(tiles).toContain('150');
    expect(el.textContent).toContain('mom_12_1: higher is better.');
  });

  it('says when names with the same value share the buckets', async () => {
    await render({ ...TEARSHEET, n_dates: 150, tied_dates: 120 });
    expect(section('Return per bucket').querySelector('.tied')!.textContent).toContain(
      'On 120 of 150 dates there were too few different values to fill every bucket.',
    );
  });

  it('says nothing about shared buckets when every bucket had its own values', async () => {
    await render({ ...TEARSHEET, tied_dates: 0 });
    expect(el.querySelector('.tied')).toBeNull();
  });

  it('says where the buckets ended, and dashes the bottom one (REQ-QUAL-A11Y-4)', async () => {
    await render({
      ...TEARSHEET,
      quantile_curves: {
        dates: ['2026-01-02', '2026-01-03'],
        series: [
          [0, -0.02],
          [0, 0.05],
        ],
        spread: [0, 0.07],
      },
    });
    const text = el.querySelector('app-time-series-chart')!.textContent!;
    expect(text).toContain('The top bucket ended the window at +5.00%, the bottom one at -2.00%.');
    expect(text).toContain('Top minus bottom ended the window at +7.00%.');
    expect(engine.last?.map((s) => !!s.dashed)).toEqual([true, false, false]);
  });

  it('lists IC per horizon in order, with the empty mark for missing figures', async () => {
    await render(TEARSHEET);
    const rows = [...section('IC per horizon').querySelectorAll('tbody tr')].map(
      (r) => r.textContent!,
    );
    expect(rows[0]).toContain('1 bar');
    expect(rows[0]).toContain('Not available');
    expect(rows[1]).toContain('21 bars');
    expect(rows[1]).toContain('0.042');
    expect(rows[1]).toContain('0.42');
  });

  it('draws a bar per bucket, a negative one leftwards from the middle', async () => {
    await render(TEARSHEET);
    const rows = section('Return per bucket').querySelectorAll('tbody tr');
    expect(rows.length).toBe(3);
    expect(rows[0].querySelector('th')!.textContent).toContain('Q1 (lowest)');
    const low = rows[0].querySelector<HTMLElement>('.bar')!;
    expect(low.classList).toContain('neg');
    const high = rows[2].querySelector<HTMLElement>('.bar')!;
    expect(high.style.width).toBe('50%');
    expect(high.style.marginLeft).toBe('50%');
  });

  it('draws each bucket and the spread as lines', async () => {
    await render(TEARSHEET);
    const series = engine.last!;
    expect(series.map((s) => s.id)).toEqual(['q1', 'q2', 'q3', 'spread']);
    expect(series[0].color).toBe('loss');
    expect(series[2].color).toBe('gain');
    expect(series[3].points.at(-1)).toEqual({ time: '2023-01-23', value: 0.046 });
  });

  it('shows IC by group, skipping empty groups, and the monthly heatmap', async () => {
    await render(TEARSHEET);
    const groups = section('IC by group');
    expect(groups.querySelectorAll('app-data-table').length).toBe(1);
    expect(groups.textContent).toContain('Technology');
    expect(groups.textContent).toContain('dollar volume');
    const cells = section('Monthly IC').querySelectorAll<HTMLElement>('tbody td');
    expect(cells.length).toBe(12);
    expect(cells[0].textContent!.trim()).toBe('0.05');
    expect(cells[0].getAttribute('style')).toContain('--up');
    expect(cells[1].getAttribute('style')).toContain('--down');
    expect(cells[2].classList).toContain('na');
  });

  it('shows the long-short book after the cost of its turnover (REQ-UNIV-FAC-9)', async () => {
    await render({
      ...TEARSHEET,
      spread_after_costs: {
        period_bars: 5,
        asset_class: 'equity',
        one_way_bps: 2.5,
        long_turnover: 0.25,
        short_turnover: 0.35,
        n_periods: 150,
        gross_mean: 0.008,
        costs_mean: 0.0003,
        net_mean: 0.0077,
        net_t: 2.1,
        periods_per_year: 50.4,
        net_annual: 0.388,
      },
    });
    const costs = section('After costs');
    expect(costs.textContent).toContain('held 5 bars at a time');
    const facts = [...costs.querySelectorAll('dl > div')].map((d) => d.textContent!.trim());
    expect(facts[0]).toContain('Before costs');
    expect(facts[0]).toContain('+0.80%');
    expect(facts[1]).toContain('-0.03%');
    expect(facts[2]).toContain('+0.77%');
    expect(facts[3]).toContain('+38.80%');
    expect(el.querySelector('.tiles')!.textContent).toContain('+38.80%');
  });

  it('leaves the cost section out when there is no estimate', async () => {
    await render(TEARSHEET);
    expect(() => section('After costs')).toThrow();
  });

  it('gives the bucket curves as a table, not as colour alone (REQ-UNIV-FAC-19)', async () => {
    await render(TEARSHEET);
    const curves = section('Cumulative return per bucket');
    const rows = [...curves.querySelectorAll('details tbody tr')].map((r) => r.textContent!);
    expect(rows.length).toBe(4);
    expect(rows[0]).toContain('Q1 (lowest)');
    expect(rows[0]).toContain('-1.50%');
    expect(rows[0]).toContain('-2.00%');
    expect(rows[2]).toContain('Q3 (highest)');
    expect(rows[2]).toContain('+3.00%');
    expect(rows[3]).toContain('Top minus bottom');
    expect(rows[3]).toContain('+4.60%');
    expect(section('Monthly IC').textContent).toContain('Each cell shows the IC of its month');
  });

  it('says the sectors are the ones known on each date (REQ-UNIV-FAC-8)', async () => {
    await render(TEARSHEET);
    expect(section('IC by group').textContent).toContain('Sectors are the ones known on each date');
  });

  it('explains a sheet with too little data', async () => {
    await render({
      ...TEARSHEET,
      status: 'n/a',
      note: 'Fewer than 10 names.',
      horizons: [],
      ic_by_group: {},
      monthly_ic: [],
      quantile_curves: { dates: [], series: [], spread: [] },
    });
    expect(el.querySelector('.note')!.textContent).toContain(
      'Not enough data for a tear sheet. Fewer than 10 names.',
    );
    expect(el.querySelectorAll('h3').length).toBe(1); // only alpha and beta
  });
});
