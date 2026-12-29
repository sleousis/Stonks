import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import type { TogetherView } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { PortfolioContextService } from '../../../core/portfolio/portfolio-context.service';
import { problem } from '../../../../testing/auth-fixtures';
import { nextRequest, page as paged, tick } from '../../../../testing/http';
import { TOGETHER } from './together.fixtures';
import { TogetherPage } from './together.page';

const URL = '/api/insights/together';
const text = (el: Element | null | undefined) =>
  (el?.textContent ?? '').replace(/\s+/g, ' ').trim();

describe('TogetherPage', () => {
  let fixture: ComponentFixture<TogetherPage>;
  let http: HttpTestingController;
  let el: HTMLElement;
  const selected = signal<string | null>('pf_2');
  const state = signal<'ready' | 'loading' | 'none'>('ready');

  beforeEach(() => {
    selected.set('pf_2');
    state.set('ready');
    TestBed.configureTestingModule({
      imports: [TogetherPage],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: PortfolioContextService,
          useValue: {
            selectedId: selected,
            live: signal(false),
            load: () => Promise.resolve(),
            current: () => ({
              id: 'pf_2',
              name: 'Main',
              kind: 'simulated',
              trading: 'paper',
              base_currency: 'USD',
            }),
            state,
            error: () => null,
            noBook: () => state() === 'none',
            query: () => (selected() ? { portfolio_id: selected() } : {}),
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(TogetherPage);
    el = fixture.nativeElement;
  });

  async function answer(view: TogetherView = TOGETHER) {
    fixture.detectChanges();
    const req = await nextRequest(http, URL, 'POST');
    req.flush(view);
    await tick();
    fixture.detectChanges();
    return req.request.body;
  }

  it('reads the picked portfolio over a year and opens with the verdict', async () => {
    expect(await answer()).toEqual({
      source: 'portfolio',
      portfolio_id: 'pf_2',
      period: '1y',
      start: null,
      as_of: null,
    });
    const page = text(el);
    expect(page).toContain('The 5 holdings with a figure spread risk like 2.4 unrelated ones.');
    expect(page).toContain('Money against risk');
    expect(page).toContain('Prices in GBP are turned into USD with the rate of each day.');
    expect(page).toContain('It is not a forecast and not advice.');
    expect(el.querySelector('app-basket-try')).not.toBeNull();
  });

  it('asks again for another portfolio', async () => {
    await answer();
    selected.set('pf_3');
    fixture.detectChanges();
    const req = await nextRequest(http, URL, 'POST');
    expect(req.request.body.portfolio_id).toBe('pf_3');
  });

  it("keeps the period and the person's own dates in the address", async () => {
    fixture.componentRef.setInput('from', '2026-01-02');
    fixture.componentRef.setInput('to', '2026-06-30');
    const body = await answer();
    expect(body).toMatchObject({ start: '2026-01-02', as_of: '2026-06-30' });
    const go = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const three = [...el.querySelectorAll<HTMLElement>('app-segmented button')].find(
      (b) => text(b) === '3M',
    )!;
    three.click();
    expect(go.mock.calls[0][1]).toMatchObject({ queryParams: { period: '3m', from: null } });
  });

  it('asks nothing while the first day is after the last', async () => {
    fixture.componentRef.setInput('from', '2026-06-30');
    fixture.componentRef.setInput('to', '2026-01-02');
    fixture.detectChanges();
    await tick(5);
    http.expectNone((r) => r.url.startsWith(URL));
    expect(text(el.querySelector('[role=alert]'))).toBe('The first day must come before the last.');
  });

  it('reads a watchlist, the first with names unless one is picked', async () => {
    fixture.componentRef.setInput('of', 'watchlist');
    fixture.detectChanges();
    const list = (id: string, name: string, tickers: string[]) => ({
      id,
      name,
      tickers,
      created_at: '',
      updated_at: '',
    });
    (await nextRequest(http, '/api/watchlists')).flush(
      paged([list('wl_0', 'Empty', []), list('wl_1', 'Chips', ['NVDA.US', 'AMD.US'])]),
    );
    await tick(5);
    const body = await answer({ ...TOGETHER, source: 'watchlist', cash: null, title: 'Chips' });
    expect(body).toMatchObject({ source: 'watchlist', watchlist_id: 'wl_1' });
    expect(body.portfolio_id).toBeUndefined();
    expect(text(el)).toContain('These 5 names spread risk like 2.4 unrelated ones.');
    expect(el.querySelector('app-basket-try')).toBeNull();
  });

  it('compares typed names only when asked, with amounts for all or none', async () => {
    fixture.componentRef.setInput('of', 'list');
    fixture.detectChanges();
    expect(text(el)).toContain('Nothing to compare yet');
    const page = fixture.componentInstance;
    const submit = async () => {
      el.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }));
      await tick();
      fixture.detectChanges();
    };
    page['typed'].set([{ ticker: 'AAPL.US', amount: 500 }, { ticker: 'MSFT.US' }]);
    fixture.detectChanges();
    await submit();
    expect(text(el.querySelector('[role=alert]'))).toContain('Give an amount for every name');

    const go = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    page['typed'].set([{ ticker: 'AAPL.US' }, { ticker: 'MSFT.US' }]);
    fixture.detectChanges();
    await submit();
    expect(go.mock.calls[0][1]).toMatchObject({ queryParams: { names: 'AAPL.US,MSFT.US' } });

    fixture.componentRef.setInput('names', 'AAPL.US,MSFT.US');
    expect(await answer({ ...TOGETHER, source: 'list', cash: null })).toMatchObject({
      source: 'list',
      names: [{ ticker: 'AAPL.US' }, { ticker: 'MSFT.US' }],
    });
  });

  it('gives no figure when too much is unmeasured, and says so', async () => {
    await answer({
      ...TOGETHER,
      whole: {
        ...TOGETHER.whole,
        independent_bets: null,
        yearly_swing: null,
        measured_share: 0.55,
      },
    });
    expect(text(el)).toContain('Only 55% of the invested money has enough price history');
    expect(text(el.querySelector('app-stat-tile'))).toContain('–');
  });

  it('names the funds it could not split, also when no fund has a stored list', async () => {
    const NOTE = 'Not split, no list of what they own: GLD.US.';
    await answer();
    expect(text(el.querySelector('app-company-risk'))).toContain(NOTE);
    expect(text(el.querySelector('.facts'))).not.toContain(NOTE);
    selected.set('pf_3');
    await answer({ ...TOGETHER, companies: [], funds: [] });
    expect(el.querySelector('app-company-risk')).toBeNull();
    expect(text(el.querySelector('.facts'))).toContain(NOTE);
  });

  it('names what has no stored currency, and why the days start late', async () => {
    await answer({ ...TOGETHER, currency_assumed: ['NEW.US'], limited_by: ['NEW.US'] });
    const facts = text(el.querySelector('.facts'));
    expect(facts).toContain('No currency is stored for NEW.US, so USD is assumed.');
    expect(facts).toContain('because nothing earlier is stored for NEW.US.');
  });

  it('explains an empty portfolio and still offers a basket', async () => {
    await answer({
      ...TOGETHER,
      holdings: [],
      left_out: [],
      groups: [],
      pairs: [],
      companies: [],
      first_day: null,
      last_day: null,
    });
    expect(text(el)).toContain('This portfolio holds only cash');
    expect(el.querySelector('app-basket-try')).not.toBeNull();
    expect(el.querySelector('app-alike-grid')).toBeNull();
  });

  it('without a portfolio it says what to do and asks nothing', async () => {
    state.set('none');
    fixture.detectChanges();
    await tick(5);
    http.expectNone((r) => r.url.startsWith(URL));
    expect(text(el)).toContain('once you have a portfolio');
  });

  it('shows an error with a way to try again', async () => {
    fixture.detectChanges();
    (await nextRequest(http, URL, 'POST')).flush(problem(500, 'boom'), {
      status: 500,
      statusText: 'Server Error',
    });
    await tick();
    fixture.detectChanges();
    expect(text(el)).toContain('Could not compare these');
    expect(text(el.querySelector('app-error-state button'))).toBe('Try again');
  });
});
