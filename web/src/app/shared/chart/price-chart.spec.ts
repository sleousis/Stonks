import { TestBed } from '@angular/core/testing';

import { moneyHidden } from '../../core/format/format';
import { tick } from '../../../testing/http';
import {
  CHART_ENGINE,
  type ChartEngine,
  type PriceChartData,
  type PriceReadout,
} from './chart-engine';
import { PriceChart } from './price-chart';

const DATA: PriceChartData = {
  candles: [
    { time: '2026-12-01', open: 10, high: 12, low: 9, close: 11, volume: 1_200_000 },
    { time: '2026-12-02', open: 11, high: 11.5, low: 10, close: 10.5, volume: null },
  ],
  overlays: [],
  markers: [],
  showVolume: true,
  currency: 'USD',
};

describe('PriceChart', () => {
  let emit: (r: PriceReadout) => void = () => undefined;

  beforeEach(() => {
    const engine = {
      create: () => {
        throw new Error('not used');
      },
      createPrice: () => ({
        setData: () => undefined,
        setTheme: () => undefined,
        onCrosshair: (l: (r: PriceReadout) => void) => (emit = l),
        move: () => undefined,
        onView: () => undefined,
        destroy: () => undefined,
      }),
    } as ChartEngine;
    TestBed.configureTestingModule({
      providers: [{ provide: CHART_ENGINE, useValue: () => Promise.resolve(engine) }],
    });
  });

  async function render() {
    const fixture = TestBed.createComponent(PriceChart);
    fixture.componentRef.setInput('data', DATA);
    fixture.componentRef.setInput('ariaLabel', 'AAA.US daily candles');
    fixture.componentRef.setInput('summary', 'AAA.US closed at $12.00.');
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('reads the last bar in the legend while the pointer is away', async () => {
    const { el } = await render();
    expect(el.querySelector('.legend .time')?.textContent).toBe('2026-12-02');
    expect(el.querySelector('.pointer-readout')).toBeNull();
  });

  it('lets the keyboard reach the legend, which scrolls sideways on phones', async () => {
    const { el } = await render();
    expect(el.querySelector('.legend')?.getAttribute('tabindex')).toBe('0');
  });

  it("names the last bar's values in words when the keyboard reaches the legend (MKT-12)", async () => {
    const { el } = await render();
    const legend = el.querySelector('.legend')!;
    expect(legend.getAttribute('role')).toBe('group');
    expect(legend.getAttribute('aria-label')).toBe(
      '2026-12-02: open $11.00, high $11.50, low $10.00, close $10.50.',
    );
  });

  it('masks a money line such as the first stop (REQ-BOOKS-X-10)', async () => {
    const stop = { id: 'stop', label: 'First stop', kind: 'line', color: 'loss', format: 'money' };
    const points = [{ time: '2026-12-02', value: 95 }];
    const { fixture, el } = await render();
    fixture.componentRef.setInput('data', { ...DATA, overlays: [{ ...stop, points }] });
    fixture.detectChanges();
    expect(el.querySelector('.legend')!.textContent).toContain('$95.00');
    moneyHidden.set(true);
    fixture.detectChanges();
    expect(el.querySelector('.legend')!.textContent).not.toContain('95');
    moneyHidden.set(false);
  });

  it('shows the OHLC readout under the pointer, beside it (F65)', async () => {
    const { fixture, el } = await render();
    emit({
      time: '2026-12-01',
      candle: DATA.candles[0],
      overlays: new Map(),
      point: { x: 40, y: 120 },
    });
    fixture.detectChanges();
    const box = el.querySelector<HTMLElement>('.pointer-readout')!;
    expect(box.getAttribute('aria-hidden')).toBe('true');
    const text = box.textContent!.replace(/\s+/g, ' ').trim();
    expect(text).toContain('2026-12-01');
    expect(text).toContain('O $10.00');
    expect(text).toContain('H $12.00');
    expect(text).toContain('L $9.00');
    // Signed, so a rise is never told by colour alone (REQ-QUAL-A11Y-4).
    expect(text).toContain('C $11.00 +10.00%');
    expect(text).toContain('V 1.2M');
    expect(box.style.left).toBe('56px');
    // The legend follows the pointer too, for screen readers and phones.
    expect(el.querySelector('.legend .time')?.textContent).toBe('2026-12-01');
  });

  it('flips the readout to the left of the pointer on the right half', async () => {
    const { fixture, el } = await render();
    const plot = el.querySelector<HTMLElement>('.plot')!;
    Object.defineProperty(plot, 'clientWidth', { value: 400 });
    emit({ time: '2026-12-01', candle: DATA.candles[0], overlays: null, point: { x: 300, y: 10 } });
    fixture.detectChanges();
    const box = el.querySelector<HTMLElement>('.pointer-readout')!;
    expect(box.style.left).toBe('');
    expect(box.style.right).toBe('116px');
  });

  it('drops the readout when the pointer leaves', async () => {
    const { fixture, el } = await render();
    emit({ time: '2026-12-01', candle: DATA.candles[0], overlays: null, point: { x: 1, y: 1 } });
    fixture.detectChanges();
    emit({ time: null, candle: null, overlays: null, point: null });
    fixture.detectChanges();
    expect(el.querySelector('.pointer-readout')).toBeNull();
  });
});
