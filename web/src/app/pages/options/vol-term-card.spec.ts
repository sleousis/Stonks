import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { tick } from '../../../testing/http';
import type { OptionVolatilityView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { VOLATILITY } from './options-test-fixtures';
import { VolTermCard } from './vol-term-card';

describe('VolTermCard', () => {
  let fixture: ComponentFixture<VolTermCard>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let queries: string[];

  async function render(view: OptionVolatilityView | 'error', expiry: string | null = null) {
    TestBed.configureTestingModule({
      imports: [VolTermCard],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(VolTermCard);
    fixture.componentRef.setInput('underlying', 'AAPL.US');
    fixture.componentRef.setInput('asOf', '2026-03-31');
    fixture.componentRef.setInput('expiry', expiry);
    el = fixture.nativeElement;
    queries = [];
    for (let i = 0; i < 8; i++) {
      fixture.detectChanges();
      for (const req of controller.match((r) => r.url.includes('/api/options/volatility/'))) {
        queries.push(new URL(req.request.urlWithParams, 'http://x').search);
        if (view === 'error') {
          req.flush(
            { title: 'Not found', detail: 'no stored option chain', status: 404 },
            { status: 404, statusText: 'Not Found' },
          );
        } else {
          req.flush(view);
        }
      }
      await tick(5);
    }
    fixture.detectChanges();
  }

  afterEach(() => controller.verify());

  it('says when the vols are solved at a flat interest rate', async () => {
    await render({ ...VOLATILITY, pricing_note: 'Priced at a flat 0.00% interest rate.' });
    expect(el.textContent).toContain('Vols and Greeks here use a flat interest rate');
  });

  it('says nothing about rates on Treasury yields', async () => {
    await render(VOLATILITY);
    expect(el.textContent).not.toContain('flat interest rate');
  });

  it('lists the at-the-money vol and expected move of each expiry', async () => {
    await render(VOLATILITY, '2026-04-17');
    expect(queries).toEqual(['?as_of=2026-03-31&expiry=2026-04-17']);
    const rows = [...el.querySelectorAll('tbody tr')].map((tr) =>
      [...tr.children].map((c) => c.textContent!.trim()),
    );
    expect(rows).toHaveLength(2);
    expect(rows[0][1]).toBe('17');
    expect(rows[0][2]).toBe('25.2%');
    expect(rows[0][3]).toMatch(/^±(US)?\$4\.70\s*\(±4\.6%\)$/);
    expect(el.querySelector('tbody tr.picked th')!.textContent).toContain('2026');
    expect(el.textContent).toContain('A rough guide, not a forecast.');
    // OPTVIEW-11: the volatility words explain themselves on tap.
    const terms = [...el.querySelectorAll('app-help-tip button')].map((b) =>
      b.getAttribute('aria-label'),
    );
    for (const term of ['Term structure', 'At-the-money IV', 'Expected move', 'Skew']) {
      expect(terms).toContain(`What is ${term}?`);
    }
  });

  it('shows IV rank and IV percentile over the stated lookback (OPTVIEW-7)', async () => {
    await render(VOLATILITY);
    const rank = el.querySelector('.iv-rank')!;
    const figures = [...rank.querySelectorAll('dd')].map((d) => d.textContent!.trim());
    expect(figures).toEqual(['45', '62']);
    expect(rank.textContent).toContain('Over the last 365 days');
    expect(rank.textContent).toContain('25.2%');
    expect(rank.textContent).toContain('18.0%');
    expect(rank.textContent).toContain('34.0%');
    const terms = [...rank.querySelectorAll('app-help-tip button')].map((b) =>
      b.getAttribute('aria-label'),
    );
    expect(terms).toEqual(['What is IV rank?', 'What is IV percentile?']);
    const track = rank.querySelector('[role="img"]')!;
    expect(track.getAttribute('aria-label')).toContain('45');
  });

  it('says how much IV history a rank still needs, or that none is stored', async () => {
    await render({
      ...VOLATILITY,
      iv_rank: { ...VOLATILITY.iv_rank!, days: 6, rank: null, percentile: null },
    });
    expect(el.querySelector('.iv-rank')!.textContent).toContain(
      'IV rank needs 20 days of history. 6 are stored so far.',
    );
    expect(el.querySelectorAll('.iv-rank dd')).toHaveLength(0);
    TestBed.resetTestingModule();
    await render({ ...VOLATILITY, iv_rank: null });
    expect(el.querySelector('.iv-rank')!.textContent).toContain(
      'No IV history is stored for this underlying yet.',
    );
  });

  it('draws the skew, puts dashed and calls solid, with a text summary', async () => {
    await render(VOLATILITY);
    const svg = el.querySelector('.skew figure svg')!;
    expect(svg.getAttribute('role')).toBe('img');
    expect(svg.getAttribute('aria-label')).toMatch(
      /^Skew for .+: implied volatility 31\.0% at strike (US)?\$90\.00 and 24\.5% at strike (US)?\$110\.00\.$/,
    );
    expect(el.querySelector('path.puts')!.getAttribute('d')).toMatch(/^M/);
    expect(el.querySelector('path.calls')!.getAttribute('d')).toMatch(/^M/);
    expect(el.querySelectorAll('.skew figure circle')).toHaveLength(4);
    expect(el.querySelector('line.spot')).not.toBeNull();
  });

  it('says so when there is no skew or no term structure', async () => {
    await render({ ...VOLATILITY, skew: [] });
    expect(el.textContent).toContain('Too few quotes with a volatility to draw a skew.');
    TestBed.resetTestingModule();
    await render({ ...VOLATILITY, term: [], skew: [] });
    expect(el.textContent).toContain('No volatility for this day');
  });

  it('shows a plain error with a retry', async () => {
    await render('error');
    expect(el.textContent).toContain('Could not load the volatility');
  });
});
