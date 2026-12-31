import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideFakeChart } from '../../../testing/fake-chart';
import { finishedJob } from '../../../testing/model-version-fixtures';
import { setTickers } from '../../../testing/ticker-field';
import type { RawTradesPlanView, RawTradesResult, RawTradesView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { RawTradesService } from '../../api/raw-trades.service';
import { ApiError } from '../../core/http/api-error';
import { JobsService } from '../../core/jobs/jobs.service';
import { RawTradesPanel } from './raw-trades-panel';
import { fetchOutcome, planProblem, sizeText, stateText } from './raw-trades-words';

const VIEW: RawTradesView = {
  keep: true,
  tickers: ['AAPL.US', 'MSFT.US'],
  max_tickers: 20,
  max_days: 90,
  max_gb: 50,
  state: 'keeping',
  state_at: '2026-12-21T15:00:00Z',
  not_streamed: [],
  stream_on: true,
  days: 12,
  bytes: 1_240_000_000,
  oldest: '2026-12-04',
  newest: '2026-12-21',
  contents: [
    { day: '2026-12-21', ticker: 'AAPL.US', trades: 512_400, quotes: 90_100, fetched: false },
    { day: '2026-12-18', ticker: 'AAPL.US', trades: 498_000, quotes: 0, fetched: true },
  ],
};

const PLAN: RawTradesPlanView = {
  ticker: 'AAPL.US',
  start: '2026-12-14',
  end: '2026-12-18',
  days: 4,
  held: 1,
  calls: 52,
  trades: 2_000_000,
  bytes: 16_000_000,
  seconds: 190,
  days_without_volume: 0,
  free_bytes: 48_000_000_000,
  free_days: 78,
  refused: null,
  refused_by: null,
};

const RESULT: RawTradesResult = {
  ticker: 'AAPL.US',
  days: 4,
  trades: 1_950_000,
  empty: [],
  failed: [],
  seconds: 170,
  stopped: null,
};

describe('RawTradesPanel', () => {
  let fixture: ComponentFixture<RawTradesPanel>;
  let el: HTMLElement;
  let api: {
    view: ReturnType<typeof vi.fn>;
    plan: ReturnType<typeof vi.fn>;
    fetch: ReturnType<typeof vi.fn>;
    result: ReturnType<typeof vi.fn>;
    bars: ReturnType<typeof vi.fn>;
    cancel: ReturnType<typeof vi.fn>;
  };

  async function settle(): Promise<void> {
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
  }

  async function render(view: RawTradesView = VIEW): Promise<void> {
    api = {
      view: vi.fn().mockResolvedValue(view),
      plan: vi.fn().mockResolvedValue(PLAN),
      fetch: vi.fn().mockResolvedValue({ id: 'job_1' }),
      result: vi.fn().mockResolvedValue(RESULT),
      bars: vi.fn().mockResolvedValue({
        ticker: 'AAPL.US',
        seconds: 5,
        truncated: true,
        bars: [0, 5].map((s) => ({
          timestamp: `2026-12-21T14:30:0${s}Z`,
          open: 250,
          high: 251,
          low: 249,
          close: 250.5,
          volume: 100,
          trades: 3,
        })),
      }),
      cancel: vi.fn().mockResolvedValue({}),
    };
    TestBed.configureTestingModule({
      imports: [RawTradesPanel],
      providers: [
        ...provideApi(),
        provideRouter([]),
        provideFakeChart(),
        { provide: RawTradesService, useValue: api },
        { provide: JobsService, useValue: { track: (id: string) => finishedJob(id) } },
      ],
    });
    fixture = TestBed.createComponent(RawTradesPanel);
    el = fixture.nativeElement;
    await settle();
  }

  function pickRange(): void {
    setTickers(fixture, 'raw-ticker', ['AAPL.US']);
    for (const [id, day] of [
      ['raw-start', '2026-12-14'],
      ['raw-end', '2026-12-18'],
    ]) {
      const input = el.querySelector<HTMLInputElement>(`#${id}`)!;
      input.value = day;
      input.dispatchEvent(new Event('change'));
    }
    fixture.detectChanges();
  }

  const button = (text: string) =>
    [...el.querySelectorAll('button')].find((b) => b.textContent!.includes(text));

  it('shows how full the store is, against its limits (REQ-LEAD-TICK-1)', async () => {
    await render();
    expect(el.textContent).toContain('1.2 GB of 50 GB');
    expect(el.textContent).toContain('12 of 90');
    expect(el.querySelector('app-status-pill')!.textContent).toContain('Keeping');
    expect(el.querySelector('a[href="/ops/settings"]')).not.toBeNull();
    expect(el.querySelector('app-data-table')!.textContent).toContain('512,400');
  });

  it('says what a full store does to the rest, and what is not streamed', async () => {
    await render({ ...VIEW, state: 'size_limit', not_streamed: ['MSFT.US'] });
    expect(el.textContent).toContain('passed the size limit');
    expect(el.textContent).toContain('minute bars go on');
    expect(el.querySelector('.callout')!.textContent).toContain('does not follow MSFT.US');
  });

  it('shows calls, size and time before a fetch, then fetches that range (REQ-LEAD-TICK-2)', async () => {
    await render();
    expect(button('Check size and time')!.disabled).toBe(true);
    pickRange();
    button('Check size and time')!.click();
    await settle();
    expect(api.plan).toHaveBeenCalledWith({
      ticker: 'AAPL.US',
      start: '2026-12-14',
      end: '2026-12-18',
    });
    expect(api.fetch).not.toHaveBeenCalled();
    const plan = el.querySelector('.plan')!.textContent!;
    expect(plan).toContain('52');
    expect(plan).toContain('about 16 MB');
    expect(plan).toContain('about 3 min');
    expect(el.textContent).toContain('1 day of this range is here already');

    button('Fetch these trades')!.click();
    await settle();
    await settle();
    expect(api.fetch).toHaveBeenCalledWith({
      ticker: 'AAPL.US',
      start: '2026-12-14',
      end: '2026-12-18',
    });
    expect(el.querySelector('.job-result')!.textContent).toContain('1,950,000 trades of 4 days');
    await settle();
    expect(api.view).toHaveBeenCalledTimes(2);
  });

  it('offers no fetch the limits cannot hold, and forgets a plan when the range changes', async () => {
    await render();
    api.plan.mockResolvedValue({ ...PLAN, free_days: 2, refused: 'x', refused_by: 'days' });
    pickRange();
    button('Check size and time')!.click();
    await settle();
    expect(el.querySelector('.callout')!.textContent).toContain('room for 2 more');
    expect(button('Fetch these trades')).toBeUndefined();
    pickRange();
    expect(el.querySelector('.plan')).toBeNull();
  });

  it('shows why the server refused the check', async () => {
    await render();
    api.plan.mockRejectedValue(new ApiError(422, 'Not possible', 'US listings only'));
    pickRange();
    button('Check size and time')!.click();
    await settle();
    expect(el.querySelector('.fetch .callout')!.textContent).toContain('US listings only');
    expect(button('Fetch these trades')).toBeUndefined();
  });

  it('draws the seconds of a stored day and reads on (REQ-LEAD-TICK-3)', async () => {
    await render();
    el.querySelector<HTMLButtonElement>('button.pick')!.click();
    await settle();
    expect(api.bars).toHaveBeenCalledWith('AAPL.US', '2026-12-21', 5, null);
    expect(el.querySelector('app-time-series-chart')).not.toBeNull();
    button('Show what follows')!.click();
    await settle();
    expect(api.bars).toHaveBeenLastCalledWith(
      'AAPL.US',
      '2026-12-21',
      5,
      '2026-12-21T14:30:10.000Z',
    );
  });
});

describe('raw trades words', () => {
  it('counts sizes the way the limit does', () => {
    expect(sizeText(1_240_000_000)).toBe('1.2 GB');
    expect(sizeText(340_000_000)).toBe('340 MB');
    expect(sizeText(2_400_000)).toBe('2.4 MB');
  });

  it('names a stream that is off, and a store that is off', () => {
    expect(stateText({ ...VIEW, state: 'waiting', stream_on: false })).toContain('stream is off');
    expect(stateText({ ...VIEW, state: 'off' })).toContain('still fetch past days');
  });

  it('says a range that is here already needs no fetch', () => {
    expect(planProblem({ ...PLAN, days: 0, held: 5 }, VIEW)).toBe(
      'Every day of this range is already here.',
    );
    expect(planProblem({ ...PLAN, refused_by: 'size' }, VIEW)).toContain('48 GB left');
  });

  it('names failed days and why a fetch ended early', () => {
    const text = fetchOutcome({
      ...RESULT,
      days: 1,
      failed: ['2026-12-16'],
      stopped: 'The data vendor refused the key of this install, so nothing more was fetched.',
    });
    expect(text).toContain('1 day of AAPL.US');
    expect(text).toContain('2026-12-16');
    expect(text).toContain('refused the key');
  });
});
