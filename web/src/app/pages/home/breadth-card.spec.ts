import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { BREADTH_POLL_MS, BreadthCard, aboveText, ageText } from './breadth-card';

const BREADTH = {
  status: 'ready',
  universe: 'the S&P 500',
  age_seconds: 12,
  refreshing: false,
  error: null,
  running_seconds: null,
  expected_seconds: 4,
  breadth: {
    as_of: '2026-09-25',
    members: 500,
    advancers: 320,
    decliners: 160,
    unchanged: 20,
    advance_decline_ratio: 2,
    above_50: { days: 50, count: 300, eligible: 500, pct: 0.6 },
    above_200: { days: 200, count: 250, eligible: 480, pct: 250 / 480 },
    new_highs: 25,
    new_lows: 4,
    high_low_window: 252,
    index: 'SPY.US',
    distribution_days: 3,
    distribution_dates: ['2026-09-10', '2026-09-17', '2026-09-23'],
    distribution_window: 25,
    lines: [
      {
        key: 'advance_decline',
        text: 'More stocks rose than fell: 320 up, 160 down.',
        tone: 'good',
      },
      {
        key: 'distribution',
        text: '3 distribution days on SPY in the last 25 sessions: some selling pressure.',
        tone: 'neutral',
      },
    ],
  },
};

describe('BreadthCard', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: BREADTH_POLL_MS, useValue: 5 },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(body: object | null, status?: number) {
    const fixture = TestBed.createComponent(BreadthCard);
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/market/breadth');
    if (status) req.flush({ detail: 'down' }, { status, statusText: 'Server error' });
    else req.flush(body);
    await tick(2);
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('shows the numbers with plain words', async () => {
    const { el } = await render(BREADTH);
    const text = el.textContent ?? '';
    expect(el.querySelector('h2')?.textContent).toContain('Market breadth');
    expect(text).toContain('320 up, 160 down');
    expect(text).toContain('60%');
    expect(text).toContain('300 of 500');
    // Rises against falls, as a split bar with words for screen readers.
    expect(el.querySelector('.split')?.getAttribute('aria-label')).toBe('320 up, 160 down');
    // One plain sentence leads; the figures wait behind Details, without jargon (F43).
    expect(el.querySelector('.lead-line')?.textContent).toContain('More stocks rose than fell');
    expect(el.querySelector('details.more summary')?.textContent).toContain('Details');
    expect(el.querySelector('details.more .figures')).not.toBeNull();
    expect(text).not.toContain('up per down');
    expect(text).toContain('25 highs, 4 lows');
    expect(text).toContain('Heavy selling days');
    expect(text).toContain('Down days on heavy volume on SPY');
    expect(text).toContain('Measured over the S&P 500.');
    // what the day in the corner means (REQ-UNIV-XC-12)
    expect(text).toContain("Days are the exchange's own dates.");
    // Never our storage word (FR-18).
    expect(text).not.toContain('lake');
    expect(text).not.toContain('Updating now');
    expect(text).toContain('in 25 sessions');
    expect(text).toContain('More stocks rose than fell');
    expect(text).toContain('nothing trades on it');
    const lines = el.querySelectorAll('ul[aria-label="What the numbers mean"] li');
    expect(lines.length).toBe(1);
    expect(lines[0].classList).toContain('neutral');
  });

  it('hides the tiles and explains an empty lake', async () => {
    const empty = {
      ...BREADTH,
      breadth: {
        ...BREADTH.breadth,
        as_of: null,
        distribution_days: null,
        lines: [{ key: 'empty', text: 'No price data yet.', tone: 'neutral' }],
      },
    };
    const { el } = await render(empty);
    expect(el.querySelector('.figures')).toBeNull();
    expect(el.querySelector('.split')).toBeNull();
    expect(el.textContent).toContain('No price data yet.');
  });

  it('offers a retry when it fails', async () => {
    const { fixture, el } = await render(null, 500);
    expect(el.textContent).toContain('Could not load breadth');
    [...el.querySelectorAll('button')].find((b) => b.textContent?.includes('Try again'))!.click();
    (await nextRequest(http, '/api/market/breadth')).flush(BREADTH);
    await tick(2);
    fixture.detectChanges();
    expect(el.textContent).toContain('320 up');
  });

  it('says the first measurement is running, then shows it without a reload', async () => {
    const computing = {
      ...BREADTH,
      status: 'computing',
      universe: null,
      breadth: null,
      age_seconds: null,
      running_seconds: 8.4,
      expected_seconds: 20,
    };
    const { fixture, el } = await render(computing);
    const status = el.querySelector('.measuring-text');
    expect(status?.getAttribute('role')).toBe('status');
    expect(status?.textContent).toContain(
      'Measuring breadth. The first run takes about 20 s (8 s so far).',
    );
    expect(el.textContent).not.toContain('Could not');
    // It asks again by itself while the measurement runs.
    (await nextRequest(http, '/api/market/breadth')).flush(BREADTH);
    await tick(2);
    fixture.detectChanges();
    expect(el.textContent).toContain('320 up');
    expect(el.querySelector('.measuring-text')).toBeNull();
  });

  it('shows why a measurement failed and offers a retry', async () => {
    const failed = {
      ...BREADTH,
      status: 'failed',
      universe: null,
      breadth: null,
      age_seconds: null,
      error: 'the lake is busy',
    };
    const { fixture, el } = await render(failed);
    expect(el.textContent).toContain('Could not measure breadth');
    expect(el.textContent).toContain('the lake is busy');
    [...el.querySelectorAll('button')].find((b) => b.textContent?.includes('Try again'))!.click();
    (await nextRequest(http, '/api/market/breadth')).flush(BREADTH);
    await tick(2);
    fixture.detectChanges();
    expect(el.textContent).toContain('320 up');
  });

  it('keeps old figures on screen with their age while newer ones are measured', async () => {
    const { fixture, el } = await render({ ...BREADTH, refreshing: true, age_seconds: 7200 });
    expect(el.textContent).toContain('320 up');
    expect(el.querySelector('.updating')?.textContent).toContain(
      'Updating now, these figures are 2 h old.',
    );
    (await nextRequest(http, '/api/market/breadth')).flush(BREADTH);
    await tick(2);
    fixture.detectChanges();
    expect(el.querySelector('.updating')).toBeNull();
  });

  it('words the age of the figures', () => {
    expect(ageText(30)).toBe('1 min');
    expect(ageText(600)).toBe('10 min');
    expect(ageText(7200)).toBe('2 h');
    expect(ageText(86_400)).toBe('1 day');
    expect(ageText(3 * 86_400)).toBe('3 days');
  });

  it('says when a stock has no average yet', () => {
    expect(aboveText({ days: 50, count: 300, eligible: 500, pct: 0.6 })).toBe('60% (300 of 500)');
    expect(aboveText({ days: 200, count: 0, eligible: 0, pct: null })).toBe('Not enough history');
  });
});
