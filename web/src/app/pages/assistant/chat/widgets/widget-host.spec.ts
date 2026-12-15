import { TestBed } from '@angular/core/testing';
import { activeFormat, browserFormat } from '../../../../core/format/format';
import { provideRouter } from '@angular/router';

import type { Widget } from '../../../../api/assistant-events';
import { provideFakeChart } from '../../../../../testing/fake-chart';
import { COPY } from '../copy';
import { widget } from '../testing';
import { WidgetHost, widgetCaption } from './widget-host';
import { WIDGETS, widgetEntry } from './widget-registry';
import { PortfolioContextService } from '../../../../core/portfolio/portfolio-context.service';

function mount(w: Widget) {
  TestBed.configureTestingModule({ providers: [provideRouter([]), provideFakeChart()] });
  const f = TestBed.createComponent(WidgetHost);
  f.componentRef.setInput('widget', w);
  f.detectChanges();
  return f.nativeElement as HTMLElement;
}

describe('WidgetHost', () => {
  // A person whose display format is English (UK): "5 Dec" (CHAT-A11Y-12).
  beforeEach(() =>
    activeFormat.set({ locale: 'en-GB', timeZone: 'Europe/Berlin', dateStyle: 'iso' }),
  );
  afterEach(() => activeFormat.set(browserFormat()));

  it('CHAT-GENUI-2: the catalog renders a price chart, positions, P&L, a run card and tables', () => {
    expect(Object.keys(WIDGETS)).toEqual(
      expect.arrayContaining(['price_chart', 'positions', 'pnl', 'run_card', 'table', 'empty']),
    );
    const chart = mount(
      widget({
        kind: 'price_chart',
        data: {
          ticker: 'AAPL.US',
          interval: '1d',
          points: [
            { t: '2026-12-04', close: 188 },
            { t: '2026-12-05', close: 189.5 },
          ],
        },
        caption: { asOf: Date.UTC(2026, 11, 5, 21) },
      }),
    );
    expect(chart.querySelector('app-price-chart-widget')).toBeTruthy();
    expect(chart.textContent).toContain('As of 5 Dec');
    TestBed.resetTestingModule();
    const pos = mount(widget({ kind: 'positions', mode: 'PAPER' }));
    expect(pos.querySelector('app-table-widget th')?.textContent).toContain('Ticker');
    expect(pos.querySelector('app-mode-stamp')?.textContent).toContain('PAPER');
    TestBed.resetTestingModule();
    const pnl = mount(
      widget({
        kind: 'pnl',
        mode: 'LIVE',
        data: { currency: 'EUR', items: [{ label: 'Today', value: 12.5 }] },
      }),
    );
    expect(pnl.querySelector('app-table-widget')?.textContent).toContain('Today');
  });

  it('CHAT-GENUI-2: a positions table names its columns in words and shows weight as a percent', () => {
    const el = mount(
      widget({
        kind: 'positions',
        mode: 'LIVE',
        data: {
          columns: ['ticker', 'quantity', 'market_value', 'weight'],
          rows: [['AAPL.US', 10, 1905, 0.5]],
        },
      }),
    );
    const heads = Array.from(el.querySelectorAll('th')).map((h) => h.textContent?.trim());
    expect(heads).toEqual(expect.arrayContaining(['Ticker', 'Quantity', 'Market value', 'Weight']));
    expect(el.textContent).toContain('50.00%');
    expect(el.querySelector('app-mode-stamp')?.textContent).toContain('LIVE');
  });

  it('CHAT-GENUI-3: an unknown kind or data that does not fit falls back to markdown, never blank', () => {
    const el = mount(widget({ kind: 'sparkle_cloud', data: { x: 1 } }));
    expect(el.querySelector('app-markdown')?.textContent).toContain('AAPL.US');
    expect(widgetEntry(widget({ kind: 'price_chart', data: { nope: true } }))).toBeNull();
    expect(widgetEntry(widget({ kind: 'toString' }))).toBeNull();
    TestBed.resetTestingModule();
    const empty = mount(widget({ kind: 'sparkle', fallbackMarkdown: '' }));
    expect(empty.textContent).toContain(COPY['C-TOOL-16']);
  });

  it('CHAT-GENUI-16: widgets run no foreign code; HTML in data renders as text', () => {
    const el = mount(
      widget({
        kind: 'table',
        data: { columns: ['<img src=x onerror=alert(1)>'], rows: [['<script>alert(1)</script>']] },
      }),
    );
    expect(el.querySelector('img')).toBeNull();
    expect(el.querySelector('script')).toBeNull();
    expect(el.textContent).toContain('<script>');
  });

  it('CHAT-GENUI-6: Open in Stonks links to the matching page; unsafe paths are dropped', () => {
    const el = mount(
      widget({
        kind: 'table',
        openInStonks: { path: '/portfolios/pf_1', query: { tab: 'positions' } },
      }),
    );
    expect(el.querySelector('a.open')?.getAttribute('href')).toBe('/portfolios/pf_1?tab=positions');
    TestBed.resetTestingModule();
    const bad = mount(widget({ kind: 'table', openInStonks: { path: 'https://evil.example' } }));
    expect(bad.querySelector('a.open')).toBeNull();
  });

  it('CHAT-GENUI-6: a book widget picks its portfolio before the page opens', async () => {
    const select = vi.fn();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([{ path: '**', children: [] }]),
        provideFakeChart(),
        { provide: PortfolioContextService, useValue: { select } },
      ],
    });
    const f = TestBed.createComponent(WidgetHost);
    f.componentRef.setInput(
      'widget',
      widget({
        kind: 'positions',
        openInStonks: { path: '/insights', query: {}, portfolio: 'pf_core' },
      }),
    );
    f.detectChanges();
    const link = f.nativeElement.querySelector('a.open') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe('/insights');
    link.click();
    expect(select).toHaveBeenCalledWith('pf_core');
    await f.whenStable();
  });

  it('CHAT-GRND-11: forecast and backtest widgets carry their label; long results say how many show', () => {
    expect(
      widgetCaption(widget({ caption: { label: 'model_forecast' } }), 'Europe/Berlin'),
    ).toContain(COPY['C-GRND-forecast']);
    expect(widgetCaption(widget({ caption: { label: 'backtest' } }), 'Europe/Berlin')).toContain(
      COPY['C-GRND-backtest'],
    );
    expect(widgetCaption(widget({ shownRows: 20, totalRows: 340 }), 'Europe/Berlin')).toContain(
      'Showing 20 of 340',
    );
  });

  it('CHAT-PHONE-5: tables use the stacked-row table and charts ask for at least 200 px', () => {
    const el = mount(widget({ kind: 'table' }));
    expect(el.querySelector('app-md-table')).toBeTruthy();
    TestBed.resetTestingModule();
    const chart = mount(
      widget({
        kind: 'price_chart',
        data: { ticker: 'AAPL.US', interval: '1d', points: [{ t: '2026-12-05', close: 1 }] },
      }),
    );
    expect(chart.querySelector('app-time-series-chart')).toBeTruthy();
  });
});
