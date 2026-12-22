import { TestBed } from '@angular/core/testing';

import { provideFakeChart } from '../../../../../testing/fake-chart';
import { formatPrice } from '../../../../core/format/format';
import { COPY } from '../copy';
import { widget } from '../testing';
import { PriceChartWidget, chartName } from './price-chart-widget';

describe('PriceChartWidget', () => {
  it('CHAT-GENUI-20: Show as table holds the same data and the chart has a descriptive name', () => {
    TestBed.configureTestingModule({ providers: [provideFakeChart()] });
    const f = TestBed.createComponent(PriceChartWidget);
    f.componentRef.setInput(
      'widget',
      widget({
        kind: 'price_chart',
        data: {
          ticker: 'AAPL.US',
          interval: '1d',
          currency: 'USD',
          adjusted: false,
          points: [
            { t: '2026-12-04', close: 188 },
            { t: '2026-12-05', close: 189.5 },
          ],
        },
      }),
    );
    f.detectChanges();
    const el = f.nativeElement as HTMLElement;
    expect(el.textContent).toContain(COPY['C-TOOL-19-unadjusted']);
    const name = chartName('AAPL.US', '1d', '2026-12-04', '2026-12-05', formatPrice(189.5, 'USD'));
    expect(el.querySelector('app-time-series-chart')).toBeTruthy();
    const toggle = Array.from(el.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === COPY['C-TOOL-18'],
    )!;
    toggle.click();
    f.detectChanges();
    const rows = el.querySelectorAll('app-md-table tbody tr');
    expect(rows.length).toBe(2);
    expect(rows[1].textContent).toContain('2026-12-05');
    expect(rows[1].textContent).toContain('189.5');
    expect(el.querySelector('app-md-table')?.textContent).toContain(name);
  });
});
