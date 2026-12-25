import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';

import { TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import { formatDate } from '../../core/format/format';

import { nextRequest, tick } from '../../../testing/http';

import { TotalsCard } from './totals-card';

describe('TotalsCard', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });

    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render() {
    const fixture = TestBed.createComponent(TotalsCard);

    fixture.detectChanges();

    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  async function settle(fixture: { detectChanges(): void }) {
    await tick(2);

    fixture.detectChanges();
  }

  it('shows paper and real money apart in EUR and never a holding', async () => {
    const { fixture, el } = await render();

    (await nextRequest(http, '/api/portfolio/totals')).flush({
      cash: 12_000,

      total_value: 250_000,

      portfolios: 4,

      owners: 3,

      currency: 'EUR',

      paper: { portfolios: 3, cash: 2_000, total_value: 50_000 },

      live: { portfolios: 1, cash: 10_000, total_value: 200_000 },

      fx_missing: ['CHF'],

      fx_date: '2026-12-11',

      fx_stale_day: '2026-11-20',
    });

    await settle(fixture);

    const text = el.textContent ?? '';

    expect(el.querySelector('h2')?.textContent).toContain('All traders');

    // REQ-PORT-PNL-18: the sums name the day of the rates they used
    expect(text).toContain(`exchange rates known on ${formatDate('2026-12-11')}`);

    // REQ-BOOKS-FX-9: an old rate is named with its day
    expect(el.querySelector('app-stale-note')?.textContent).toContain(formatDate('2026-11-20'));

    expect(text).toMatch(/Real money\s*€200,000\.00/);

    expect(text).toMatch(/Paper\s*€50,000\.00/);

    expect(text).not.toContain('250,000');

    expect(text).toContain('never added together');

    expect(text).toContain('CHF');

    expect(text).toMatch(/Portfolios\s*4/);

    expect(text).toMatch(/Traders\s*3/);

    expect(text).toContain("Admins never see anyone's holdings.");

    expect(el.querySelector('.live-frame, .live')).toBeNull();
  });

  it('shows nothing when totals are held back, never an empty panel (M3)', async () => {
    const { fixture, el } = await render();

    (await nextRequest(http, '/api/portfolio/totals')).flush({
      cash: 0,

      total_value: 0,

      portfolios: 2,

      owners: 2,

      suppressed: true,
    });

    await settle(fixture);

    const text = el.textContent ?? '';

    expect(text.trim()).toBe('');

    expect(el.querySelector('app-stat-tile')).toBeNull();

    expect(el.querySelector('section.panel')).toBeNull();
  });

  it('offers a retry when the totals fail', async () => {
    const { fixture, el } = await render();

    (await nextRequest(http, '/api/portfolio/totals')).flush(
      { detail: 'down' },

      { status: 500, statusText: 'Server error' },
    );

    await settle(fixture);

    expect(el.textContent).toContain('Could not load totals');

    [...el.querySelectorAll('button')].find((b) => b.textContent?.includes('Try again'))!.click();

    (await nextRequest(http, '/api/portfolio/totals')).flush({
      cash: 0,

      total_value: 1,

      portfolios: 1,

      owners: 1,

      currency: 'EUR',

      paper: { portfolios: 1, cash: 0, total_value: 1 },
    });

    await settle(fixture);

    expect(el.textContent).toMatch(/Paper\s*€1\.00/);
  });
});
