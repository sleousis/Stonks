// The only file that imports the charting library (TradingView Lightweight
// Charts, Apache-2.0). Everything else talks to the ChartEngine interface.
import {
  type AutoscaleInfo,
  BaselineSeries,
  CandlestickSeries,
  type CandlestickData,
  HistogramSeries,
  type HistogramData,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  LineSeries,
  type LineData,
  LineStyle,
  type MouseEventParams,
  type SeriesMarker,
  type SeriesType,
  type Time,
  type UTCTimestamp,
  createChart,
  createSeriesMarkers,
} from 'lightweight-charts';

import { formatPoint, moneyHidden } from '../../core/format/format';
import { axisFormatter, axisTick, flatRange, isDay, priceAxisFormat } from './axis-format';
import type {
  Candle,
  ChartEngine,
  ChartHandle,
  ChartMark,
  ChartPoint,
  ChartSeries,
  ChartTheme,
  CrosshairReadout,
  PriceChartData,
  PriceChartHandle,
  PriceMarker,
  PriceReadout,
} from './chart-engine';
import { newCandleWindow } from './chart-engine';
import { type ChartMove, type ChartViewState, moveRange, viewState } from './chart-view';

const LOWER_PANE_STRETCH = 0.35;

/** The price axis fits itself. Only the time axis can be dragged, and the view
 *  buttons do the same without a drag (WCAG 2.5.7). */
const TIME_AXIS_ONLY = { time: true, price: false };

/** The view of one chart: buttons move it, and every change is told once. */
class ViewControl {
  private bars = 0;
  private listener: ((s: ChartViewState | null) => void) | null = null;
  private last = '';

  constructor(private readonly chart: IChartApi) {
    chart.timeScale().subscribeVisibleLogicalRangeChange(() => this.tell());
  }

  setBars(bars: number): void {
    this.bars = bars;
    this.tell();
  }

  onView(listener: (s: ChartViewState | null) => void): void {
    this.listener = listener;
    this.last = '';
    this.tell();
  }

  move(move: ChartMove): void {
    const scale = this.chart.timeScale();
    if (move === 'all') return scale.fitContent();
    const range = scale.getVisibleLogicalRange();
    if (range) scale.setVisibleLogicalRange(moveRange(range, this.bars, move));
  }

  stop(): void {
    this.listener = null;
  }

  private tell(): void {
    if (!this.listener) return;
    const state = viewState(this.chart.timeScale().getVisibleLogicalRange(), this.bars);
    const key = JSON.stringify(state);
    if (key === this.last) return;
    this.last = key;
    this.listener(state);
  }
}

function toTime(time: string): Time {
  if (isDay(time)) return time;
  return Math.floor(Date.parse(time) / 1000) as UTCTimestamp;
}

function fromTime(time: Time | undefined): string | null {
  if (time === undefined) return null;
  if (typeof time === 'string') return time;
  if (typeof time === 'number') return new Date(time * 1000).toISOString();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${time.year}-${pad(time.month)}-${pad(time.day)}`;
}

/** Both charts label moments in the person's zone; the library alone would use UTC. */
const TIME_SCALE = {
  borderVisible: false,
  fixLeftEdge: true,
  fixRightEdge: true,
  tickMarkFormatter: (time: Time, mark: number) => axisTick(fromTime(time), mark),
};

function toData(points: readonly ChartPoint[]): LineData<Time>[] {
  // The library requires strictly ascending, unique times.
  const byTime = new Map<string | number, LineData<Time>>();
  for (const p of points) {
    if (!Number.isFinite(p.value)) continue;
    const time = toTime(p.time);
    byTime.set(time as string | number, { time, value: p.value });
  }
  return [...byTime.values()].sort((a, b) =>
    (a.time as string | number) < (b.time as string | number) ? -1 : 1,
  );
}

class LightweightChart implements ChartHandle {
  private readonly chart: IChartApi;
  private readonly series = new Map<string, ISeriesApi<SeriesType>>();
  private readonly marks = new Map<string, ISeriesMarkersPluginApi<Time>>();
  private specs: readonly ChartSeries[] = [];
  private theme: ChartTheme;
  private listener: ((r: CrosshairReadout) => void) | null = null;
  private readonly resizeObserver: ResizeObserver | null = null;
  private readonly view: ViewControl;
  private frame = 0;

  constructor(container: HTMLElement, theme: ChartTheme) {
    this.theme = theme;
    this.chart = createChart(container, {
      width: container.clientWidth,
      height: container.clientHeight,
      handleScroll: {
        vertTouchDrag: false,
        horzTouchDrag: true,
        mouseWheel: false,
        pressedMouseMove: true,
      },
      handleScale: { mouseWheel: false, pinch: true, axisPressedMouseMove: TIME_AXIS_ONLY },
      rightPriceScale: { borderVisible: false },
      timeScale: TIME_SCALE,
      localization: { timeFormatter: (time: Time) => formatPoint(fromTime(time)) },
      crosshair: { mode: 0 },
      layout: { attributionLogo: false, panes: { enableResize: false } },
    });
    this.applyTheme();
    this.chart.subscribeCrosshairMove((p) => this.emitCrosshair(p));
    this.view = new ViewControl(this.chart);
    // Our own observer (instead of `autoSize`) resizes on the next frame, which
    // avoids "ResizeObserver loop" errors when the layout reflows.
    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(() => {
        cancelAnimationFrame(this.frame);
        this.frame = requestAnimationFrame(() =>
          this.chart.resize(container.clientWidth, container.clientHeight),
        );
      });
      this.resizeObserver.observe(container);
    }
  }

  setSeries(specs: readonly ChartSeries[]): void {
    this.specs = specs;
    const wanted = new Set(specs.map((s) => s.id));
    for (const [id, api] of this.series) {
      if (!wanted.has(id)) {
        this.marks.get(id)?.detach();
        this.marks.delete(id);
        this.chart.removeSeries(api);
        this.series.delete(id);
      }
    }
    // Each pane is one price axis: pick its label style once from all its values.
    const paneValues = new Map<number, number[]>();
    for (const spec of specs) {
      const pane = spec.pane ?? 0;
      const values = paneValues.get(pane) ?? [];
      for (const p of spec.points) values.push(p.value);
      paneValues.set(pane, values);
    }
    // A flat pane (one day of history, or a value that has not moved) would
    // get a hair-thin autoscale range whose rounded ticks all read the same
    // ("US$10,000" three times). Give it a band around the value instead.
    const flatRanges = new Map<number, { minValue: number; maxValue: number }>();
    for (const [pane, values] of paneValues) {
      const range = flatRange(values);
      if (range) flatRanges.set(pane, range);
    }
    for (const spec of specs) {
      let api = this.series.get(spec.id);
      if (!api) {
        api =
          spec.kind === 'area'
            ? this.chart.addSeries(
                BaselineSeries,
                { baseValue: { type: 'price', price: 0 } },
                spec.pane ?? 0,
              )
            : this.chart.addSeries(LineSeries, {}, spec.pane ?? 0);
        this.series.set(spec.id, api);
      }
      api.applyOptions({
        ...this.seriesStyle(spec),
        priceFormat: {
          type: 'custom',
          formatter: axisFormatter(
            spec.format,
            paneValues.get(spec.pane ?? 0) ?? [],
            spec.currency,
          ),
          minMove: 0.0001,
        },
        title: '',
        lastValueVisible: true,
        priceLineVisible: false,
        autoscaleInfoProvider: flatAutoscale(flatRanges.get(spec.pane ?? 0)),
      });
      api.setData(toData(spec.points));
      this.paintMarks(spec, api);
    }
    // One point has no time span: a lone day label under it says nothing.
    const longest = Math.max(0, ...specs.map((s) => s.points.length));
    const timeVisible = specs.some((s) => s.points.some((p) => !isDay(p.time)));
    this.chart.applyOptions({ timeScale: { visible: longest >= 2, timeVisible } });
    const panes = this.chart.panes();
    if (panes.length > 1) {
      panes[0].setStretchFactor(1 - LOWER_PANE_STRETCH);
      for (const pane of panes.slice(1)) pane.setStretchFactor(LOWER_PANE_STRETCH);
    }
    this.chart.timeScale().fitContent();
    this.view.setBars(new Set(specs.flatMap((s) => toData(s.points).map((d) => d.time))).size);
  }

  setTheme(theme: ChartTheme): void {
    this.theme = theme;
    this.applyTheme();
    for (const spec of this.specs) {
      const api = this.series.get(spec.id);
      api?.applyOptions(this.seriesStyle(spec));
      if (api) this.paintMarks(spec, api);
    }
  }

  onCrosshair(listener: (r: CrosshairReadout) => void): void {
    this.listener = listener;
  }

  move(move: ChartMove): void {
    this.view.move(move);
  }

  onView(listener: (s: ChartViewState | null) => void): void {
    this.view.onView(listener);
  }

  destroy(): void {
    this.listener = null;
    this.marks.clear();
    this.view.stop();
    this.resizeObserver?.disconnect();
    cancelAnimationFrame(this.frame);
    this.chart.remove();
  }

  private applyTheme(): void {
    const t = this.theme;
    this.chart.applyOptions({
      layout: {
        background: { color: t.background },
        textColor: t.text,
        fontFamily: t.font,
        fontSize: 11,
        panes: { separatorColor: t.border, separatorHoverColor: t.border },
      },
      grid: {
        vertLines: { visible: false },
        horzLines: { color: t.grid, style: LineStyle.Dotted },
      },
    });
  }

  /** A series' numbered marks, in ink above its points, in order of time. */
  private paintMarks(spec: ChartSeries, api: ISeriesApi<SeriesType>): void {
    const wanted: readonly ChartMark[] = spec.marks ?? [];
    let plugin = this.marks.get(spec.id);
    if (!plugin) {
      if (wanted.length === 0) return;
      plugin = createSeriesMarkers(api, []);
      this.marks.set(spec.id, plugin);
    }
    const color = this.theme.colors.ink;
    plugin.setMarkers(
      sortedByTime(
        wanted.map<SeriesMarker<Time>>((m) => ({
          time: toTime(m.time),
          position: 'aboveBar',
          shape: 'circle',
          color,
          text: m.text,
          size: 1,
        })),
      ),
    );
  }

  private seriesStyle(spec: ChartSeries) {
    const color = this.theme.colors[spec.color];
    if (spec.kind === 'area') {
      // Filled between the line and zero (drawdown hangs below the zero line),
      // a wash of the line colour from 16% at the line to nothing.
      return {
        topLineColor: color,
        topFillColor1: withAlpha(color, 0.16),
        topFillColor2: withAlpha(color, 0),
        bottomLineColor: color,
        bottomFillColor1: withAlpha(color, 0),
        bottomFillColor2: withAlpha(color, 0.16),
        lineWidth: 2 as const,
      };
    }
    return {
      color,
      lineWidth: 2 as const,
      lineStyle: spec.dashed ? LineStyle.Dashed : LineStyle.Solid,
    };
  }

  private emitCrosshair(p: MouseEventParams<Time>): void {
    if (!this.listener) return;
    if (!p.time || !p.point) {
      this.listener({ time: null, values: null });
      return;
    }
    const values = new Map<string, number>();
    for (const [id, api] of this.series) {
      const d = p.seriesData.get(api) as { value?: number } | undefined;
      if (d && typeof d.value === 'number') values.set(id, d.value);
    }
    this.listener({ time: fromTime(p.time), values });
  }
}

/** `#rrggbb` → `rgba(r, g, b, a)`; other colour strings pass through. */
function withAlpha(color: string, alpha: number): string {
  const m = /^#([0-9a-f]{6})$/i.exec(color.trim());
  if (!m) return color;
  const n = parseInt(m[1], 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

function sortedByTime<T extends { time: Time }>(rows: T[]): T[] {
  const byTime = new Map<string | number, T>();
  for (const r of rows) byTime.set(r.time as string | number, r);
  return [...byTime.values()].sort((a, b) =>
    (a.time as string | number) < (b.time as string | number) ? -1 : 1,
  );
}

const MARKER_STYLE: Record<
  PriceMarker['kind'],
  { position: 'aboveBar' | 'belowBar' | 'inBar'; shape: SeriesMarker<Time>['shape'] }
> = {
  buy: { position: 'belowBar', shape: 'arrowUp' },
  sell: { position: 'aboveBar', shape: 'arrowDown' },
  entry: { position: 'belowBar', shape: 'circle' },
  exit: { position: 'aboveBar', shape: 'circle' },
  change: { position: 'inBar', shape: 'square' },
};

/** The volume pane's share of the plot height. */
const VOLUME_PANE_STRETCH = 0.2;

/**
 * Candles with moving-average lines on top, markers for fills (B below, S
 * above) and strategy signals (dots), and volume in its own pane below
 * (F65): no axis labels of its own, so the price axis never reads as
 * volume. Up candles use the gain colour, down candles the loss colour;
 * volume is a quiet grey so the price reads first.
 */
class LightweightPriceChart implements PriceChartHandle {
  private readonly chart: IChartApi;
  private readonly candles: ISeriesApi<'Candlestick'>;
  private volume: ISeriesApi<'Histogram'> | null = null;
  private readonly markers: ISeriesMarkersPluginApi<Time>;
  private readonly overlays = new Map<string, ISeriesApi<'Line'>>();
  private data: PriceChartData = {
    candles: [],
    overlays: [],
    markers: [],
    showVolume: true,
    currency: null,
  };
  private byTime = new Map<string, Candle>();
  private theme: ChartTheme;
  private listener: ((r: PriceReadout) => void) | null = null;
  private readonly resizeObserver: ResizeObserver | null = null;
  private readonly view: ViewControl;
  private frame = 0;

  constructor(container: HTMLElement, theme: ChartTheme) {
    this.theme = theme;
    this.chart = createChart(container, {
      width: container.clientWidth,
      height: container.clientHeight,
      handleScroll: {
        vertTouchDrag: false,
        horzTouchDrag: true,
        mouseWheel: false,
        pressedMouseMove: true,
      },
      // The wheel scrolls the page; zoom with the range buttons, a pinch or the axis.
      handleScale: { mouseWheel: false, pinch: true, axisPressedMouseMove: TIME_AXIS_ONLY },
      rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.08, bottom: 0.06 } },
      timeScale: TIME_SCALE,
      localization: { timeFormatter: (time: Time) => formatPoint(fromTime(time)) },
      crosshair: { mode: 0 },
      layout: { attributionLogo: false, panes: { enableResize: false } },
    });
    this.candles = this.chart.addSeries(CandlestickSeries, { priceLineVisible: false });
    this.markers = createSeriesMarkers(this.candles, []);
    this.applyTheme();
    this.chart.subscribeCrosshairMove((p) => this.emitCrosshair(p));
    this.view = new ViewControl(this.chart);
    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(() => {
        cancelAnimationFrame(this.frame);
        this.frame = requestAnimationFrame(() =>
          this.chart.resize(container.clientWidth, container.clientHeight),
        );
      });
      this.resizeObserver.observe(container);
    }
  }

  setData(data: PriceChartData): void {
    const firstLoad = newCandleWindow(this.data.candles, data.candles);
    this.data = data;
    this.byTime = new Map(data.candles.map((c) => [c.time, c]));
    this.candles.applyOptions({ priceFormat: priceAxisFormat(moneyHidden()) });
    this.candles.setData(
      sortedByTime(
        data.candles
          .filter((c) => [c.open, c.high, c.low, c.close].every(Number.isFinite))
          .map<CandlestickData<Time>>((c) => ({
            time: toTime(c.time),
            open: c.open,
            high: c.high,
            low: c.low,
            close: c.close,
          })),
      ),
    );
    this.chart.applyOptions({
      timeScale: { timeVisible: data.candles.some((c) => !isDay(c.time)) },
    });
    this.showVolumePane(data.showVolume);
    this.paintVolume();
    const wanted = new Set(data.overlays.map((o) => o.id));
    for (const [id, api] of this.overlays) {
      if (!wanted.has(id)) {
        this.chart.removeSeries(api);
        this.overlays.delete(id);
      }
    }
    for (const spec of data.overlays) {
      let api = this.overlays.get(spec.id);
      if (!api) {
        api = this.chart.addSeries(LineSeries, {
          lineWidth: 1,
          lastValueVisible: false,
          priceLineVisible: false,
          crosshairMarkerVisible: false,
        });
        this.overlays.set(spec.id, api);
      }
      api.applyOptions(this.overlayStyle(spec));
      api.setData(toData(spec.points));
    }
    this.paintMarkers();
    if (firstLoad) this.chart.timeScale().fitContent();
    this.view.setBars(this.byTime.size);
  }

  setTheme(theme: ChartTheme): void {
    this.theme = theme;
    this.applyTheme();
    this.paintVolume();
    this.paintMarkers();
    for (const spec of this.data.overlays) {
      this.overlays.get(spec.id)?.applyOptions(this.overlayStyle(spec));
    }
  }

  onCrosshair(listener: (r: PriceReadout) => void): void {
    this.listener = listener;
  }

  move(move: ChartMove): void {
    this.view.move(move);
  }

  onView(listener: (s: ChartViewState | null) => void): void {
    this.view.onView(listener);
  }

  destroy(): void {
    this.listener = null;
    this.view.stop();
    this.resizeObserver?.disconnect();
    cancelAnimationFrame(this.frame);
    this.chart.remove();
  }

  private applyTheme(): void {
    const t = this.theme;
    this.chart.applyOptions({
      layout: {
        background: { color: t.background },
        textColor: t.text,
        fontFamily: t.font,
        fontSize: 11,
      },
      grid: {
        vertLines: { visible: false },
        horzLines: { color: t.grid, style: LineStyle.Dotted },
      },
    });
    const up = t.colors.gain;
    const down = t.colors.loss;
    this.candles.applyOptions({
      upColor: up,
      downColor: down,
      borderUpColor: up,
      borderDownColor: down,
      wickUpColor: up,
      wickDownColor: down,
    });
  }

  /** Volume in pane 1 while shown; the pane goes away with it. */
  private showVolumePane(show: boolean): void {
    if (show && !this.volume) {
      this.volume = this.chart.addSeries(
        HistogramSeries,
        {
          // An overlay scale of its own: scaled to its pane, with no axis
          // labels, so the price axis is the only one (F65).
          priceScaleId: 'volume',
          priceFormat: { type: 'volume' },
          lastValueVisible: false,
          priceLineVisible: false,
        },
        1,
      );
      this.volume.priceScale().applyOptions({ scaleMargins: { top: 0.12, bottom: 0 } });
      const panes = this.chart.panes();
      panes[0]?.setStretchFactor(1 - VOLUME_PANE_STRETCH);
      panes[1]?.setStretchFactor(VOLUME_PANE_STRETCH);
    } else if (!show && this.volume) {
      this.chart.removeSeries(this.volume);
      this.volume = null;
      if (this.chart.panes().length > 1) this.chart.removePane(1);
    }
  }

  private paintVolume(): void {
    if (!this.volume) return;
    const up = withAlpha(this.theme.colors.muted, 0.35);
    const down = withAlpha(this.theme.colors.muted, 0.2);
    this.volume.setData(
      sortedByTime(
        this.data.candles
          .filter((c) => c.volume !== null && Number.isFinite(c.volume))
          .map<HistogramData<Time>>((c) => ({
            time: toTime(c.time),
            value: c.volume as number,
            color: c.close >= c.open ? up : down,
          })),
      ),
    );
  }

  private paintMarkers(): void {
    const colors = this.theme.colors;
    const color: Record<PriceMarker['kind'], string> = {
      buy: colors.primary,
      sell: colors.ink,
      entry: colors.violet,
      exit: colors.violet,
      change: colors.muted,
    };
    const marks = this.data.markers.map<SeriesMarker<Time>>((m) => ({
      time: toTime(m.time),
      position: MARKER_STYLE[m.kind].position,
      shape: MARKER_STYLE[m.kind].shape,
      color: m.live ? colors.brass : color[m.kind],
      text: m.text,
      size: m.kind === 'buy' || m.kind === 'sell' ? 1 : 0.6,
    }));
    marks.sort((a, b) => ((a.time as string | number) < (b.time as string | number) ? -1 : 1));
    this.markers.setMarkers(marks);
  }

  private overlayStyle(spec: ChartSeries) {
    return {
      color: this.theme.colors[spec.color],
      lineStyle: spec.dashed ? LineStyle.Dashed : LineStyle.Solid,
    };
  }

  private emitCrosshair(p: MouseEventParams<Time>): void {
    if (!this.listener) return;
    const time = fromTime(p.time);
    if (!time || !p.point) {
      this.listener({ time: null, candle: null, overlays: null, point: null });
      return;
    }
    const overlays = new Map<string, number>();
    for (const [id, api] of this.overlays) {
      const d = p.seriesData.get(api) as { value?: number } | undefined;
      if (d && typeof d.value === 'number') overlays.set(id, d.value);
    }
    this.listener({
      time,
      candle: this.byTime.get(time) ?? null,
      overlays,
      point: { x: p.point.x, y: p.point.y },
    });
  }
}

export const lightweightChartEngine: ChartEngine = {
  create: (container, theme) => new LightweightChart(container, theme),
  createPrice: (container, theme) => new LightweightPriceChart(container, theme),
};

/** Keep a flat pane's band; otherwise the library's own autoscale. */
function flatAutoscale(range: { minValue: number; maxValue: number } | undefined) {
  return (base: () => AutoscaleInfo | null): AutoscaleInfo | null =>
    range ? { priceRange: range } : base();
}
