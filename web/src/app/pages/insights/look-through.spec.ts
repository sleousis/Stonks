import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import { formatDate } from '../../core/format/format';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, tick } from '../../../testing/http';
import { LOOK_THROUGH } from './insights.fixtures';
import { LookThroughPanel, lookThroughRows } from './look-through';

describe('LookThroughPanel', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: PortfolioContextService,
          useValue: { query: () => ({ portfolio_id: 'pf_1' }) },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(portfolio: string | null = 'pf_1') {
    const fixture = TestBed.createComponent(LookThroughPanel);
    fixture.componentRef.setInput('portfolio', portfolio);
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  async function settle(fixture: { detectChanges(): void }) {
    await tick(2);
    fixture.detectChanges();
  }

  it('shows your real weight in a name across funds', async () => {
    const { fixture, el } = await render();
    const req = await nextRequest(http, '/api/insights/look-through');
    expect(req.request.urlWithParams).toContain('portfolio_id=pf_1');
    req.flush(LOOK_THROUGH);
    await settle(fixture);
    const text = el.textContent ?? '';
    expect(el.querySelector('h2')?.textContent).toContain('Inside your funds');
    expect(text).toContain('Apple Inc (AAPL.US)');
    expect(text).toContain('23.5%');
    expect(text).toContain('20.0% direct, 3.5% through SPY.US');
    expect(text).toContain('All through SPY.US');
    expect(text).toContain('SPY.US: 10% of its holdings are listed, as of');
    expect(text).toContain('Not in the fund list');
    expect(text).toContain('leave out');
  });

  it('hides itself when no held fund has a list', async () => {
    const { fixture, el } = await render();
    (await nextRequest(http, '/api/insights/look-through')).flush({
      ...LOOK_THROUGH,
      look_through: {
        ...LOOK_THROUGH.look_through,
        funds: [],
        fund_value: 0,
        listed_fund_value: 0,
      },
    });
    await settle(fixture);
    expect(el.classList).toContain('is-hidden');
  });

  it('lists a holding with no matching ticker even when no fund has a list', async () => {
    // REQ-BOOKS-LT-9: never dropped, so the panel stays.
    const { fixture, el } = await render();
    (await nextRequest(http, '/api/insights/look-through')).flush({
      ...LOOK_THROUGH,
      not_looked_through: [{ symbol: 'IE00WORLD', value: 300 }],
      look_through: {
        ...LOOK_THROUGH.look_through,
        funds: [],
        fund_value: 0,
        listed_fund_value: 0,
        names: [
          {
            key: 'IE00WORLD',
            name: null,
            value: 300,
            weight: 0.03,
            direct_value: 300,
            fund_value: 0,
            funds: [],
          },
        ],
      },
    });
    await settle(fixture);
    expect(el.classList).not.toContain('is-hidden');
    const row = el.querySelector('tbody tr')?.textContent ?? '';
    expect(row).toContain('IE00WORLD');
    expect(row).toContain('300');
    expect(row).toContain('not looked through, no matching ticker');
  });

  it('dates each list and marks an old one as stale (REQ-BOOKS-LT-7)', async () => {
    const [spy] = LOOK_THROUGH.look_through.funds;
    const funds = [
      { ...spy, age_days: 20, stale: false },
      { ...spy, fund: 'OLD.US', as_of: '2026-04-01', age_days: 177, stale: true },
    ];
    const { fixture, el } = await render();
    (await nextRequest(http, '/api/insights/look-through')).flush({
      ...LOOK_THROUGH,
      look_through: { ...LOOK_THROUGH.look_through, funds },
    });
    await settle(fixture);
    const lines = [...el.querySelectorAll('p.hint')].map((p) => p.textContent ?? '');
    const fresh = lines.find((l) => l.includes('SPY.US:'))!;
    const old = lines.find((l) => l.includes('OLD.US:'))!;
    expect(fresh).not.toContain('Stale');
    expect(old).toContain(formatDate('2026-04-01'));
    expect(old).toContain('Stale: the list is 177 days old');
  });

  it('tags a fund that has no list', () => {
    const lt = {
      ...LOOK_THROUGH.look_through,
      names: [
        {
          key: 'VWRL.LSE',
          name: null,
          value: 1_000,
          weight: 0.1,
          direct_value: 1_000,
          fund_value: 0,
          funds: [],
        },
      ],
    };
    const rows = lookThroughRows(lt, 'names', 10_000, ['VWRL.LSE']);
    expect(rows[0].detail).toBe('fund, no list');
    expect(rows.at(-1)).toMatchObject({ label: 'Not in the fund list', value: 4_500 });
  });

  it('tags a synced holding with no matching ticker as not looked through', () => {
    // REQ-BOOKS-LT-9: listed with its value, never dropped.
    const lt = {
      ...LOOK_THROUGH.look_through,
      names: [
        {
          key: 'IE00WORLD',
          name: null,
          value: 300,
          weight: 0.03,
          direct_value: 300,
          fund_value: 0,
          funds: [],
        },
      ],
    };
    const rows = lookThroughRows(lt, 'names', 10_000, [], ['IE00WORLD']);
    expect(rows[0]).toMatchObject({
      key: 'IE00WORLD',
      value: 300,
      detail: 'not looked through, no matching ticker',
    });
  });

  it('switches to sectors and names the unlisted rest plainly', async () => {
    const { fixture, el } = await render();
    (await nextRequest(http, '/api/insights/look-through')).flush(LOOK_THROUGH);
    await settle(fixture);
    const sector = [...el.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === 'Sector',
    )!;
    sector.click();
    fixture.detectChanges();
    const list = el.querySelector('table.rows');
    expect(list?.querySelector('caption')?.textContent).toContain('Sector');
    expect(list?.textContent).toContain('Not in the fund list');
    expect(list?.textContent).toContain('Cash');
    expect(list?.textContent).toContain('Technology');
  });

  it('waits for a portfolio and offers a retry on failure', async () => {
    const { fixture, el } = await render(null);
    await settle(fixture);
    http.expectNone('/api/insights/look-through');
    fixture.componentRef.setInput('portfolio', 'pf_1');
    fixture.detectChanges();
    (await nextRequest(http, '/api/insights/look-through')).flush(
      { detail: 'down' },
      { status: 500, statusText: 'Server error' },
    );
    await settle(fixture);
    expect(el.textContent).toContain('Could not look inside your funds');
  });

  it('builds rows for each view', () => {
    const rows = lookThroughRows(LOOK_THROUGH.look_through, 'country', 10_000);
    expect(rows).toEqual([
      {
        key: 'US',
        label: 'US',
        value: 2_500,
        weight: 0.25,
        detail: '20.0% direct, 5.0% through funds',
      },
    ]);
  });

  it('shows a skeleton while it loads and nothing without a portfolio (REQ-BOOKS-ST-1)', async () => {
    const { fixture, el } = await render();
    expect(el.classList).not.toContain('is-hidden');
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    (await nextRequest(http, '/api/insights/look-through')).flush({
      ...LOOK_THROUGH,
      currency: 'EUR',
      unpriced: ['AAA.US'],
      unconverted: ['7203.TSE'],
      notes: ['JPY holdings are left out of the EUR total until an exchange rate is loaded.'],
    });
    await settle(fixture);
    // REQ-BOOKS-ST-2
    const partial = [...el.querySelectorAll('app-left-out-note')].map((n) => n.textContent);
    expect(partial).toHaveLength(2);
    expect(partial[0]).toContain('1 holding has no price and is left out: AAA.US.');
    expect(partial[1]).toContain(
      '1 holding has no exchange rate to EUR and is left out: 7203.TSE.',
    );
    expect(el.textContent).not.toContain('JPY holdings are left out');
    expect((await render(null)).el.classList).toContain('is-hidden');
  });
});
