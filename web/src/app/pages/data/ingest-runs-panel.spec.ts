import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { IngestRunView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { CoveragePanel } from './coverage-panel';
import { fallbackSources, IngestRunsPanel, runMs, warningCount } from './ingest-runs-panel';

function runRow(i: number): IngestRunView {
  return {
    id: i,
    source: 'eodhd',
    kind: 'prices',
    started_at: '2026-09-25T20:00:00Z',
    finished_at: '2026-09-25T20:01:00Z',
    tickers_ok: 1,
    tickers_failed: 0,
    status: 'ok',
    error: null,
  };
}

describe('runMs', () => {
  it('reads a run with no zone as UTC and gives its length', () => {
    expect(
      runMs({ started_at: '2026-12-06T18:23:00', finished_at: '2026-12-06T18:23:00.400Z' }),
    ).toBe(400);
    expect(runMs({ started_at: '2026-12-06T18:23:00Z', finished_at: null })).toBeNull();
  });
});

describe('the quality summary', () => {
  it('counts the warnings and names the fallback sources', () => {
    const run: IngestRunView = {
      ...runRow(1),
      quality: {
        bars_checked: 30,
        bars_quarantined: 1,
        warnings: { gap: 2, stale: 1 },
        supplied_by: { 'A.US': 'yahoo', 'B.US': 'yahoo' },
      },
    };
    expect(warningCount(run)).toBe(3);
    expect(fallbackSources(run)).toContain('(2)');
    expect(warningCount(runRow(2))).toBeNull();
    expect(fallbackSources(runRow(2))).toBe('');
  });
});

describe('data panels', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
  });

  async function settle(fixture: { detectChanges(): void }) {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  it('ingest history explains itself without command-line steps', async () => {
    const fixture = TestBed.createComponent(IngestRunsPanel);
    fixture.detectChanges();
    (await nextRequest(http, '/api/ingest/runs')).flush({
      items: [],
      total: 0,
      limit: 15,
      offset: 0,
    });
    await settle(fixture);
    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    // Nobody signed in as an admin: only an admin can start an update.
    expect(text).toContain('or an admin starts one');
    expect(text).not.toMatch(/ingest/i);
    expect(text).not.toMatch(/stonks|command line/);
  });

  it('ingest history keeps the page on screen while the next one loads', async () => {
    const fixture = TestBed.createComponent(IngestRunsPanel);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    (await nextRequest(http, '/api/ingest/runs')).flush({
      items: Array.from({ length: 15 }, (_, i) => runRow(i)),
      total: 45,
      limit: 15,
      offset: 0,
    });
    await settle(fixture);
    [...el.querySelectorAll<HTMLButtonElement>('.pager button')]
      .find((b) => b.textContent?.trim() === 'Next')!
      .click();
    await settle(fixture);
    const req = await nextRequest(http, '/api/ingest/runs');
    expect(req.request.urlWithParams).toContain('offset=15');
    expect(el.querySelector('app-loading-state')).toBeNull();
    expect(el.querySelector('.busy-bar')).not.toBeNull();
    req.flush({
      items: Array.from({ length: 15 }, (_, i) => runRow(15 + i)),
      total: 45,
      limit: 15,
      offset: 15,
    });
    await settle(fixture);
    expect(el.querySelector('.pager .range')?.textContent).toContain('16–30 of 45');
    expect(el.querySelector('.busy-bar')).toBeNull();
  });

  it('coverage longer than a page sorts and filters on the server', async () => {
    const fixture = TestBed.createComponent(CoveragePanel);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const row = (i: number) => ({
      ticker: `T${i}.US`,
      interval: '1d',
      first_bar: '2025-01-02T00:00:00Z',
      last_bar: '2026-12-04T00:00:00Z',
      rows: 100 + i,
    });
    (await nextRequest(http, '/api/market/coverage')).flush({
      items: Array.from({ length: 25 }, (_, i) => row(i)),
      total: 60,
      limit: 25,
      offset: 0,
    });
    await settle(fixture);
    const sortPrices = [...el.querySelectorAll<HTMLButtonElement>('thead button.sort')].find((b) =>
      b.textContent?.includes('Prices'),
    )!;
    sortPrices.click();
    await settle(fixture);
    const sorted = await nextRequest(http, '/api/market/coverage');
    expect(sorted.request.urlWithParams).toContain('sort=rows');
    expect(sorted.request.urlWithParams).toContain('dir=desc');
    sorted.flush({ items: [row(59)], total: 60, limit: 25, offset: 0 });
    await settle(fixture);
    const select = el.querySelector<HTMLSelectElement>('#coverage-freshness')!;
    select.value = 'old';
    select.dispatchEvent(new Event('change'));
    await settle(fixture);
    const filtered = await nextRequest(http, '/api/market/coverage');
    expect(filtered.request.urlWithParams).toContain('freshness=old');
    filtered.flush({ items: [], total: 0, limit: 25, offset: 0 });
    await settle(fixture);
    expect(el.textContent).toContain('No series match');
    expect(el.textContent).toContain('Clear filters');
  });

  it('coverage says "price data", not "the lake"', async () => {
    const fixture = TestBed.createComponent(CoveragePanel);
    fixture.detectChanges();
    (await nextRequest(http, '/api/market/coverage')).flush({
      items: [],
      total: 0,
      limit: 25,
      offset: 0,
    });
    await settle(fixture);
    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('No price data yet');
    expect(text).not.toContain('lake');
  });
});
