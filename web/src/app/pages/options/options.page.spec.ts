import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { ADMIN, TRADER } from '../../../testing/auth-fixtures';
import { provideFakeChart } from '../../../testing/fake-chart';
import { nextRequest, tick } from '../../../testing/http';
import { tickerChips } from '../../../testing/ticker-field';
import type { OptionChainView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { JOB_FETCH, JOB_POLL_MS } from '../../core/jobs/jobs.service';
import {
  BACKTEST,
  CHAIN,
  PAYOFF,
  STRATEGIES,
  STRUCTURES,
  UNDERLYING,
  VOLATILITY,
  job,
} from './options-test-fixtures';
import { OptionsPage } from './options.page';
import { provideFakeDataCoverage } from '../../../testing/fake-data-coverage';

describe('OptionsPage', () => {
  let fixture: ComponentFixture<OptionsPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let posted: Record<string, unknown>;
  let chainQueries: string[];
  let underlyings: unknown[];
  let payoffFails: boolean;
  let chain: OptionChainView;

  async function open(me = TRADER): Promise<void> {
    TestBed.configureTestingModule({
      imports: [OptionsPage],
      providers: [
        provideFakeDataCoverage(),
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideFakeChart(),
        { provide: JOB_FETCH, useValue: () => Promise.reject(new Error('no stream')) },
        { provide: JOB_POLL_MS, useValue: 1 },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(me);
    await loading;
    fixture = TestBed.createComponent(OptionsPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    await settle();
  }

  beforeEach(() => {
    posted = {};
    chainQueries = [];
    underlyings = [UNDERLYING];
    payoffFails = false;
    chain = CHAIN;
  });

  afterEach(() => controller.verify());

  function respond(req: TestRequest): void {
    const url = new URL(req.request.urlWithParams, 'http://localhost');
    const path = url.pathname;
    if (req.request.method === 'POST') {
      posted[path] = req.request.body;
      if (path === '/api/options/payoff') {
        if (payoffFails) {
          return req.flush(
            { title: 'Invalid request', detail: 'no liquid legs for covered_call', status: 422 },
            { status: 422, statusText: 'Unprocessable Entity' },
          );
        }
        return req.flush(PAYOFF);
      }
      if (path === '/api/options/backtests') {
        return req.flush(job('ob-1', { status: 'queued', progress: 0 }), {
          status: 202,
          statusText: 'Accepted',
        });
      }
    }
    switch (path) {
      case '/api/options/underlyings':
        return req.flush({ items: underlyings, total: underlyings.length, limit: 100, offset: 0 });
      case '/api/options/runs':
        return req.flush({ items: [], total: 0, limit: 100, offset: 0 });
      case '/api/options/strategies':
        return req.flush(STRATEGIES);
      case '/api/options/structures':
        return req.flush(STRUCTURES);
      case '/api/options/chains/AAPL.US':
        chainQueries.push(url.search);
        return req.flush(chain);
      case '/api/options/volatility/AAPL.US':
        return req.flush(VOLATILITY);
      case '/api/options/covered-calls':
        return req.flush({ portfolio_id: 'pf_default', delta: 0.3, dte: 30, rows: [], income: 0 });
      case '/api/jobs/ob-1':
        return req.flush(job('ob-1'));
      case '/api/options/backtests/ob-1/result':
        return req.flush(BACKTEST);
    }
    throw new Error(`unexpected ${req.request.method} ${path}`);
  }

  async function settle(rounds = 12): Promise<void> {
    for (let i = 0; i < rounds; i++) {
      controller.match(() => true).forEach(respond);
      await tick(5);
      fixture.detectChanges();
    }
  }

  function panel(title: string): HTMLElement {
    const h = [...el.querySelectorAll('h2')].find((x) => x.textContent!.trim().startsWith(title));
    if (!h) throw new Error(`no panel ${title}`);
    return h.closest('section')!;
  }

  function button(root: HTMLElement, text: string): HTMLButtonElement {
    const b = [...root.querySelectorAll('button')].find((x) => x.textContent!.trim() === text);
    if (!b) throw new Error(`no button ${text}`);
    return b as HTMLButtonElement;
  }

  it('says that a run here is on paper and opens the first stored chain', async () => {
    await open();
    // The standfirst is built from the chain it opened.
    expect(el.querySelector('app-page-header .standfirst')!.textContent).toMatch(
      /^AAPL\.US at (?:US)?\$[\d.]+\. \d+ strikes, expiry in \d+ days\.$/,
    );
    expect(el.querySelector('app-page-header')!.textContent).not.toContain('Greeks');
    expect(el.querySelector('[role="note"]')!.textContent).toContain(
      'What you start on this page trades on paper.',
    );
    const chain = panel('Chain');
    expect(chain.textContent).toContain('Generated chains, not market quotes');
    // ADV-XC-4: a generated chain says research only, nothing trades, in one line.
    expect(chain.querySelector('app-research-only')!.textContent).toBe(
      'Research only, nothing trades.',
    );
    expect(el.querySelector('app-mode-stamp')).toBeNull();
    expect(chain.textContent).toContain('Expiry 2026-04-17, 17 days');
    expect(chain.querySelector('caption')!.textContent).toContain('Option chain by strike');
    const headers = [...chain.querySelectorAll('th')].map((th) =>
      th.textContent!.replace(/\s+/g, ' ').trim(),
    );
    // Prices are in one currency: it shows once, under the price headers.
    expect(headers).toContain('Call bid US$');
    expect(headers).toContain('Put delta');
    // One Calls and one Puts header over their halves, never a word per column.
    const groups = [...chain.querySelectorAll('th[scope="colgroup"]')];
    expect(groups.map((g) => g.textContent!.trim())).toEqual(['Call options', 'Put options']);
    expect(groups[0].getAttribute('colspan')).toBe('4');
    // F74: bid, ask, IV and delta first; More columns adds the Greeks and open interest.
    expect(headers).not.toContain('Put vega');
    const more = [...chain.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent!.trim() === 'More columns',
    )!;
    expect(more.getAttribute('aria-pressed')).toBe('false');
    more.click();
    fixture.detectChanges();
    expect(more.getAttribute('aria-pressed')).toBe('true');
    const all = [...chain.querySelectorAll('th')].map((th) => th.textContent!.trim());
    expect(all).toContain('Put vega');
    expect(all).toContain('Call open interest');
    // Every header sorts the chain; the strike order comes first.
    const strikeHead = chain.querySelector('th.strike')!;
    expect(strikeHead.getAttribute('aria-sort')).toBe('ascending');
    const bid = [...chain.querySelectorAll('thead th')].find((th) =>
      th.textContent!.trim().startsWith('Call bid'),
    )!;
    bid.querySelector<HTMLButtonElement>('button.sort')!.click();
    fixture.detectChanges();
    expect(bid.getAttribute('aria-sort')).toBe('descending');
    expect(strikeHead.getAttribute('aria-sort')).toBeNull();
    expect(chain.querySelector('.spot-row')).toBeNull();
    expect(chain.textContent).toContain('Barone-Adesi Whaley (American)');
    expect(chainQueries).toEqual(['']);
  });

  it('shows a dash with a reason to tap where the IV could not be solved', async () => {
    const row = CHAIN.rows[0];
    chain = {
      ...CHAIN,
      rows: [{ ...row, call: { ...row.call!, iv: null, iv_reason: 'below_intrinsic' } }],
    };
    await open();
    const tips = [...el.querySelectorAll('.chain tbody app-help-tip')];
    expect(tips.length).toBe(1);
    const cell = tips[0].closest('td')!;
    expect(cell.textContent!.trim()).toBe('–');
    expect(tips[0].querySelector('button')!.getAttribute('aria-label')).toBe(
      'Why is there no implied volatility?',
    );
    const panel = tips[0].querySelector<HTMLElement>('[popover]')!;
    panel.dispatchEvent(Object.assign(new Event('toggle'), { newState: 'open' }));
    fixture.detectChanges();
    expect(panel.textContent).toContain('at or below what using the option now is worth');
  });

  it('says nothing about age or rates for a fresh chain on Treasury yields', async () => {
    await open();
    const section = panel('Chain');
    expect(section.textContent).not.toContain('These quotes are from');
    expect(section.querySelector('.pricing-note')).toBeNull();
  });

  it('marks a stale chain and a flat interest rate', async () => {
    chain = {
      ...CHAIN,
      stale: true,
      trading_days_old: 5,
      pricing_note: 'Priced at a flat 0.00% interest rate: no Treasury yields are stored.',
    };
    await open();
    const section = panel('Chain');
    expect(section.textContent).toContain('These quotes are from');
    expect(section.textContent).toContain('5 trading days ago');
    expect(section.querySelector('.pricing-note')!.textContent).toContain(
      'Vols and Greeks here use a flat interest rate',
    );
  });

  it('asks for another date and expiry, and switches to puts only', async () => {
    await open();
    const chain = panel('Chain');
    const day = chain.querySelector<HTMLInputElement>('#op-day')!;
    day.value = '2026-02-02';
    day.dispatchEvent(new Event('change'));
    await settle();
    expect(chainQueries.at(-1)).toBe('?as_of=2026-02-02');
    const expiry = chain.querySelector<HTMLSelectElement>('#op-expiry')!;
    expiry.value = '2026-05-15';
    expiry.dispatchEvent(new Event('change'));
    await settle();
    expect(chainQueries.at(-1)).toBe('?as_of=2026-02-02&expiry=2026-05-15');
    const puts = [...chain.querySelectorAll<HTMLButtonElement>('[role="radio"]')].find(
      (b) => b.textContent!.trim() === 'Put options',
    )!;
    puts.click();
    fixture.detectChanges();
    const headers = [...chain.querySelectorAll('th')].map((th) => th.textContent!.trim());
    expect(headers).toContain('Delta');
    expect(headers.some((h) => h.startsWith('Call bid'))).toBe(false);
  });

  it('keeps the chain side in the address, so Back and a shared link return to it (REQ-UX-NAV-12)', async () => {
    await open();
    const chain = panel('Chain');
    [...chain.querySelectorAll<HTMLButtonElement>('[role="radio"]')]
      .find((b) => b.textContent!.trim() === 'Call options')!
      .click();
    fixture.detectChanges();
    await settle();
    expect(TestBed.inject(Router).url).toContain('chain_side=calls');
    await TestBed.inject(Router).navigateByUrl('/?chain_side=puts');
    await settle();
    expect(chain.querySelector('#op-chain')!.getAttribute('data-side')).toBe('puts');
  });

  it('draws a payoff with the structure parameters', async () => {
    await open();
    const payoff = panel('Payoff');
    expect(payoff.querySelector<HTMLInputElement>('#op-param-dte')!.value).toBe('35');
    expect(payoff.querySelector('#op-param-short_delta')).not.toBeNull();
    const dte = payoff.querySelector<HTMLInputElement>('#op-param-dte')!;
    dte.value = '45';
    dte.dispatchEvent(new Event('input'));
    button(payoff, 'Draw payoff').click();
    await settle();
    expect(posted['/api/options/payoff']).toEqual({
      underlying: 'AAPL.US',
      as_of: null,
      structure: 'bull_call_spread',
      dte: 45,
      long_delta: 0.5,
      short_delta: 0.25,
    });
    expect(payoff.querySelector('app-payoff-diagram')).not.toBeNull();
    expect(payoff.textContent).toMatch(/Sell 1 call (US)?\$110\.00/);

    // OPTVIEW-5: a day before expiry adds its own line.
    const day = payoff.querySelector<HTMLInputElement>('#op-value-date')!;
    day.value = '2026-04-10';
    day.dispatchEvent(new Event('change'));
    button(payoff, 'Draw payoff').click();
    await settle();
    expect(posted['/api/options/payoff']).toEqual({
      underlying: 'AAPL.US',
      as_of: null,
      structure: 'bull_call_spread',
      dte: 45,
      long_delta: 0.5,
      short_delta: 0.25,
      priced_on: '2026-04-10',
    });
  });

  it('shows the volatility of the chain it opened, with tap tips on every term', async () => {
    await open();
    const vol = panel('Volatility');
    expect(vol.querySelector('app-vol-term-card')).not.toBeNull();
    expect(vol.textContent).toContain('Term structure');
    expect(vol.querySelectorAll('tbody tr')).toHaveLength(2);
    // OPTVIEW-11: strike and expiry explain themselves on tap, never on hover only.
    const chainTerms = [...panel('Chain').querySelectorAll('app-help-tip button')].map((b) =>
      b.getAttribute('aria-label'),
    );
    expect(chainTerms).toContain('What is Strike?');
    expect(chainTerms).toContain('What is Expiry?');
  });

  it('shows a payoff that cannot be built inline, and notes shares held', async () => {
    await open();
    payoffFails = true;
    const payoff = panel('Payoff');
    const structure = payoff.querySelector<HTMLSelectElement>('#op-structure')!;
    structure.value = 'covered_call';
    structure.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(payoff.textContent).toContain("Includes one contract's worth of shares held.");
    expect(payoff.querySelector('#op-param-delta')).not.toBeNull();
    button(payoff, 'Draw payoff').click();
    await settle();
    expect(payoff.textContent).toContain('Could not draw this payoff');
    expect(payoff.textContent).toContain('No liquid legs');
  });

  it('lists the strategies with their hypotheses', async () => {
    await open();
    const list = panel('Options strategies');
    expect(list.textContent).toContain('Cash secured put');
    // F132: one line on what it is for, not its own name again.
    expect(list.textContent).toContain('Bet on direction with the loss capped.');
    expect(list.textContent).toContain('Momentum picks the direction');
  });

  it('runs a backtest and shows its verdict and checks', async () => {
    await open();
    const bt = panel('Backtest');
    expect(tickerChips(bt, 'obt-underlyings')).toEqual(['AAPL.US']);
    expect(bt.querySelector<HTMLInputElement>('#obt-start')!.value).toBe('2026-01-02');
    button(bt, 'Run backtest').click();
    await settle();
    expect(bt.textContent).toContain('Pick a strategy.');
    expect(posted['/api/options/backtests']).toBeUndefined();

    const select = bt.querySelector<HTMLSelectElement>('#obt-strategy')!;
    select.value = 'cash_secured_put';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(bt.textContent).toContain('earns the volatility premium');
    button(bt, 'Run backtest').click();
    await settle(20);
    expect(posted['/api/options/backtests']).toEqual({
      strategy: 'cash_secured_put',
      underlyings: ['AAPL.US'],
      start: '2026-01-02',
      end: '2026-03-31',
      cash: 100000,
      params: { delta: 0.3 },
      validation: true,
    });
    expect(bt.textContent).toContain('Checks failed');
    expect(bt.textContent).toContain('never evidence');
    // LAB-UI-4: a backtest result is simulated research, with no PAPER or LIVE stamp.
    expect(bt.querySelector('app-research-only')!.textContent).toContain('Simulated research');
    expect(bt.querySelector('app-mode-stamp')).toBeNull();
    expect(bt.textContent).toContain('1.20%');
    expect(bt.textContent).toContain('Not available');
    const checks = [...bt.querySelectorAll('.checks li')].map((li) => li.textContent!);
    expect(checks[0]).toContain('Out of sample');
    expect(checks[1]).toContain('Doubled fees');
  });

  it('explains an empty lake without sending anyone to a terminal', async () => {
    underlyings = [];
    await open();
    expect(el.textContent).toContain('No option chains stored yet');
    expect(el.querySelector('app-options-backtest')).toBeNull();
    // OPTVIEW-14: what the page does and that it trades on paper, no command for a trader.
    expect(el.querySelector('.first-run')!.textContent).toContain('Once chains are stored');
    expect(el.querySelector('[role="note"]')!.textContent).toContain(
      'What you start on this page trades on paper.',
    );
    expect(el.querySelector('.admin-load')).toBeNull();
  });

  it('gives an admin the one command that loads chains', async () => {
    underlyings = [];
    await open(ADMIN);
    expect(el.querySelector('.admin-load code')!.textContent).toBe(
      'uv run stonks options ingest --underlyings AAPL.US',
    );
  });
});
