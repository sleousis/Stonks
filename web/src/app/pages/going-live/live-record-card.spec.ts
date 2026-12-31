import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, input } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';

import type { LiveRecordView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import type { ChartSeries } from '../../shared/chart/chart-engine';
import { compareStorageKey } from '../../shared/chart/compare-with';
import { TimeSeriesChart } from '../../shared/chart/time-series-chart';
import { nextRequest, tick } from '../../../testing/http';
import { LiveRecordCard, eventMarks, phraseTone, recordSeries } from './live-record-card';

/** The chart, stubbed: its own spec covers drawing. */
@Component({ selector: 'app-time-series-chart', template: 'chart' })
class StubChart {
  readonly series = input.required<readonly ChartSeries[]>();
  readonly ariaLabel = input.required<string>();
  readonly summary = input.required<string | null>();
  readonly height = input(280);
}

const EMPTY: LiveRecordView = {
  money: 'paper',
  portfolio_id: 'pf_b',
  first_day: null,
  sessions: 0,
  points: [],
  gap_sentence: 'No real-money session is recorded yet.',
  phrase: 'too_early',
  phrase_words: 'Too early to tell',
  phrase_reason: '0 of the 63 sessions needed to compare',
  proof: { sessions: 0, needed: null, sharpe: null, proven: false, words: 'Not proof yet' },
  expectation: null,
  events: [],
};

const RECORD: LiveRecordView = {
  ...EMPTY,
  money: 'real_money',
  first_day: '2026-12-14',
  sessions: 2,
  points: [
    { day: '2026-12-15', live: 1.02, model: 1.01, replay: 1.01, test_low: 0.99, test_high: 1.01 },
    {
      day: '2026-12-16',
      live: null,
      live_missing: 'the value is not known',
      model: 1.02,
      replay: 1.0201,
      test_low: 0.98,
      test_high: 1.02,
    },
  ],
  gap_sentence: 'Over 1 session the portfolio returned +2.00% and the replayed test +1.00%.',
  proof: { sessions: 1, needed: 680, sharpe: 1.0, proven: false, words: 'Not proof yet' },
  expectation: {
    first_day: '2026-12-14',
    created_at: '2026-12-14T13:00:00+00:00',
    strategies: [{ strategy_id: 'mom', weight: 1, mode: 'auto', version: 3 }],
    settings: {},
    yearly_return_low: -0.1,
    yearly_return_mid: 0.12,
    yearly_return_high: 0.3,
    worst_drop: 0.2,
    turnover_annual: 4,
    drag_annual: 0.004,
    missing: [],
  },
  events: [
    { day: '2026-12-15', kind: 'amount', title: 'Amount changed', reason: 'add 1,000' },
    { day: '2026-12-16', kind: 'halt', title: 'Trading halted', reason: 'news day' },
  ],
};

describe('record helpers', () => {
  it('draws each line from the same start, and leaves a gap where a value is missing', () => {
    const series = recordSeries(RECORD);
    expect(series.map((s) => s.id)).toEqual(['live', 'replay', 'model', 'test_high', 'test_low']);
    const live = series.find((s) => s.id === 'live')!;
    expect(live.points).toEqual([{ time: '2026-12-15', value: expect.closeTo(0.02, 6) }]);
    expect(live.color).toBe('brass');
    // told apart by style and label too, never by colour alone
    expect(series.find((s) => s.id === 'replay')!.dashed).toBe(true);
    expect(new Set(series.map((s) => s.label)).size).toBe(series.length);
  });

  it('never draws a paper result in brass (REQ-LEAD-GAP-2)', () => {
    const [own, replay] = recordSeries({ ...RECORD, money: 'paper' });
    expect(own).toMatchObject({ id: 'live', label: 'Your paper result', color: 'primary' });
    expect(own.dashed ?? false).not.toBe(replay.dashed);
  });

  it('marks each event on the chart, numbered as the list below it', () => {
    const live = recordSeries(RECORD).find((s) => s.id === 'live')!;
    // the live line has no value on 2026-12-16, so its halt sits on the replay line
    expect(live.marks).toEqual([{ time: '2026-12-15', text: '1' }]);
    const replay = recordSeries(RECORD).find((s) => s.id === 'replay')!;
    expect(replay.marks).toEqual([{ time: '2026-12-16', text: '2' }]);
    expect(recordSeries(RECORD).find((s) => s.id === 'model')!.marks ?? []).toEqual([]);
  });

  it('puts an event between sessions on the next session, and one day of events on one mark', () => {
    const points = [
      { day: '2026-12-14', live: 1, model: 1, replay: 1 },
      { day: '2026-12-15', live: 1.01, model: 1.01, replay: 1.01 },
    ];
    const events = [
      { day: '2026-12-13', kind: 'deposit' as const, title: 'Deposit', reason: 'weekend' },
      { day: '2026-12-15', kind: 'halt' as const, title: 'Halt', reason: 'a' },
      { day: '2026-12-15', kind: 'manual_order' as const, title: 'Order', reason: 'b' },
      { day: '2026-12-20', kind: 'limit' as const, title: 'Limit', reason: 'after the last' },
    ];
    expect(eventMarks(points, events)).toEqual(
      new Map([
        [
          'live',
          [
            { time: '2026-12-14', text: '1' },
            { time: '2026-12-15', text: '2, 3, 4' },
          ],
        ],
      ]),
    );
    expect(eventMarks([], events)).toEqual(new Map());
  });

  it('gives each phrase its tone', () => {
    expect(phraseTone('on_track')).toBe('positive');
    expect(phraseTone('below_test')).toBe('warn');
    expect(phraseTone('too_early')).toBe('neutral');
  });
});

describe('LiveRecordCard', () => {
  let fixture: ComponentFixture<LiveRecordCard>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    TestBed.overrideComponent(LiveRecordCard, {
      remove: { imports: [TimeSeriesChart] },
      add: { imports: [StubChart] },
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(view: LiveRecordView): Promise<HTMLElement> {
    fixture = TestBed.createComponent(LiveRecordCard);
    fixture.componentRef.setInput('portfolioId', 'pf_b');
    fixture.detectChanges();
    (await nextRequest(http, '/api/portfolios/pf_b/live/record')).flush(view);
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('says the record starts with real money when there is none yet', async () => {
    const el = await render(EMPTY);
    expect(el.querySelector('[data-testid="record-empty"]')).toBeTruthy();
    expect(el.querySelector('app-time-series-chart')).toBeNull();
  });

  it('shows a paper follower the same card, named paper (REQ-LEAD-GAP-2)', async () => {
    const el = await render({ ...RECORD, money: 'paper' });
    expect(el.querySelector('h2')!.textContent).toContain('Paper record');
    expect(el.querySelector('[data-testid="record-paper"]')!.textContent).toContain(
      'No real money moved',
    );
    expect(el.querySelector('.expected')!.textContent).not.toContain('Nobody can change it');
    expect(el.textContent).not.toContain('Your real money');
  });

  it('draws no empty chart before the first session', async () => {
    const el = await render({ ...EMPTY, first_day: '2026-12-14' });
    expect(el.querySelector('app-time-series-chart')).toBeNull();
    expect(el.querySelector('[data-testid="record-gap"]')).not.toBeNull();
  });

  it('shows the gap, the phrase, proof, the frozen expectation and the events', async () => {
    const el = await render(RECORD);
    expect(el.querySelector('[data-testid="record-gap"]')!.textContent).toContain('+2.00%');
    expect(el.querySelector('.panel-head')!.textContent).toContain('Too early to tell');
    expect(el.querySelector('[data-testid="record-proof"]')!.textContent).toContain(
      'Not proof yet',
    );
    expect(el.querySelector('[data-testid="record-proof"]')!.textContent).toContain('680');
    expect(el.querySelector('.expected')!.textContent).toContain('Nobody can change it');
    const events = [...el.querySelectorAll('.event-list > li')];
    expect(events.map((li) => li.getAttribute('data-kind'))).toEqual(['amount', 'halt']);
    expect(events[1].textContent).toContain('news day');
    // the number links each row to its mark on the chart
    expect(events.map((li) => li.querySelector('.mark')!.textContent!.trim())).toEqual(['1', '2']);
  });

  it('says why the result differs from its test, month by month (REQ-LEAD-GAP-10)', async () => {
    const el = await render({
      ...RECORD,
      gap_months: [
        {
          month: '2026-12',
          sessions: 2,
          gap_bps: -42,
          limit_bps: 10,
          explained: false,
          verdict: 'Not explained',
          parts: [
            { part: 'costs', bps: -12 },
            { part: 'unexplained', bps: -30 },
          ],
        },
      ],
    });
    const month = el.querySelector('[data-month="2026-12"]')!;
    expect(month.textContent).toContain('December 2026');
    expect(month.textContent).toContain('Not explained');
    expect(month.querySelector('[data-part="costs"]')!.textContent).toContain('0.12%');
  });

  it('draws the lines a person adds, over the dates of the record (REQ-LEAD-GAP-8)', async () => {
    const key = compareStorageKey('none');
    localStorage.setItem(key, JSON.stringify([{ kind: 'ticker', id: 'SPY.US' }]));
    try {
      const el = await render(RECORD);
      const asked = await nextRequest(http, '/api/charts/returns');
      expect(asked.request.urlWithParams).toContain('start=2026-12-14');
      expect(asked.request.urlWithParams).toContain('end=2026-12-16');
      asked.flush({
        start: '2026-12-14',
        end: '2026-12-16',
        missing: [],
        lines: [
          {
            kind: 'ticker',
            id: 'SPY.US',
            name: 'US companies',
            total_return: 0.03,
            points: [
              { day: '2026-12-14', value: 1 },
              { day: '2026-12-16', value: 1.03 },
            ],
          },
        ],
      });
      await tick();
      fixture.detectChanges();
      await tick();
      expect(el.querySelector('app-compare-with .results')!.textContent).toContain('US companies');
      const chart = fixture.debugElement.query(By.directive(StubChart))
        .componentInstance as StubChart;
      expect(chart.series().at(-1)).toMatchObject({ label: 'US companies', format: 'percent' });
    } finally {
      localStorage.removeItem(key);
    }
  });

  it('says how far past the need a proven result is', async () => {
    const el = await render({
      ...RECORD,
      proof: { sessions: 300, needed: 260, sharpe: 1.6, proven: true, words: 'Proof' },
    });
    expect(el.querySelector('[data-testid="record-proof"]')!.textContent).toContain(
      '300 days, past the 260 needed',
    );
  });

  it('names the portfolio in its heading when a page shows several records', async () => {
    fixture = TestBed.createComponent(LiveRecordCard);
    fixture.componentRef.setInput('portfolioId', 'pf_b');
    fixture.componentRef.setInput('bookName', 'Real');
    fixture.detectChanges();
    (await nextRequest(http, '/api/portfolios/pf_b/live/record')).flush(EMPTY);
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const heading = el.querySelector('h2')!;
    expect(heading.textContent).toContain('Paper record, Real');
    expect(heading.id).toBe('record-title-pf_b');
    expect(el.querySelector('section')!.getAttribute('aria-labelledby')).toBe('record-title-pf_b');
  });
});
