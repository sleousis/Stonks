import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { PlanDateView, PlanView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { activeLanguage } from '../../core/i18n/language';
import { loadGreek } from '../../core/i18n/translate';
import { ToastService } from '../../core/notify/toast.service';
import { type JobHandle, JobsService } from '../../core/jobs/jobs.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { setTickers, tickerChips } from '../../../testing/ticker-field';
import { PREVIEW_DEBOUNCE_MS } from './plan-preview';
import { PlanPage } from './plan.page';

function plan(over: Partial<PlanView> = {}): PlanView {
  return {
    id: 'pln_1',
    portfolio_id: 'pf_1',
    portfolio_name: 'Savings',
    status: 'active',
    version: 1,
    terms: {
      name: 'Two funds',
      amount: 200,
      currency: 'EUR',
      cadence: 'monthly',
      first_date: '2026-03-31',
      target: { kind: 'mix', weights: { 'AAA.XETRA': 0.6, 'BBB.XETRA': 0.4 } },
      acts: 'remind',
      book: 'paper',
      drift_band: 0.05,
    },
    next_book: 'own',
    money: 'real',
    skip_date: null,
    currency: 'EUR',
    carried: 12.5,
    holdings: { 'AAA.XETRA': 3 },
    next: {
      due_date: '2026-05-31',
      trade_date: '2026-06-01',
      skipped: false,
      currency: 'EUR',
      amount: 200,
      carried: 12.5,
      lines: [
        {
          ticker: 'AAA.XETRA',
          currency: 'EUR',
          trade_date: '2026-06-01',
          shares: 1,
          money: 127.5,
          price: 101.2,
          price_date: '2026-05-29',
          status: 'open',
          entered_by_you: false,
        },
        {
          ticker: 'BBB.XETRA',
          currency: 'EUR',
          trade_date: '2026-06-01',
          shares: 0,
          money: 85,
          price: 140,
          price_date: '2026-05-29',
          reason: 'one share costs more than the money for it',
          status: 'skipped',
          entered_by_you: false,
        },
      ],
      estimated_fees: 2.5,
      fee_share: 0.0125,
      fee_warning: true,
    },
    created_at: '2026-03-01T10:00:00Z',
    updated_at: '2026-03-01T10:00:00Z',
    ...over,
  };
}

function day(over: Partial<PlanDateView> = {}): PlanDateView {
  return {
    due_date: '2026-04-30',
    state: 'reminded',
    book: 'own',
    version: 1,
    currency: 'EUR',
    amount: 200,
    carried_in: 0,
    carried_out: 12.5,
    late_days: 0,
    lines: [
      {
        ticker: 'AAA.XETRA',
        currency: 'EUR',
        trade_date: '2026-04-30',
        shares: 1,
        money: 120,
        price: 100,
        price_date: '2026-04-29',
        status: 'done',
        entered_by_you: true,
        entered_shares: 1,
        entered_price: 99.5,
        entered_fee: 1,
      },
      {
        ticker: 'BBB.XETRA',
        currency: 'EUR',
        trade_date: '2026-04-30',
        shares: 2,
        money: 80,
        price: 40,
        price_date: '2026-04-29',
        status: 'open',
        entered_by_you: false,
      },
    ],
    ...over,
  };
}

describe('PlanPage', () => {
  let fixture: ComponentFixture<PlanPage>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockReturnValue(true);
    vi.spyOn(session, 'whyNot').mockReturnValue(null);
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
  });

  afterEach(() => {
    activeLanguage.set('en');
    // the mix asks which portfolios the planner can open
    http.match((r) => r.url.startsWith('/api/portfolios')).forEach((r) => r.flush(page([])));
    http.verify();
  });

  async function render(p = plan(), dates = [day()]) {
    fixture = TestBed.createComponent(PlanPage);
    fixture.componentRef.setInput('id', p.id);
    fixture.detectChanges();
    (await nextRequest(http, `/api/plans/${p.id}`)).flush(p);
    (await nextRequest(http, `/api/plans/${p.id}/dates`)).flush(page(dates));
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    return fixture.nativeElement as HTMLElement;
  }

  function type(id: string, value: string): void {
    const el = fixture.nativeElement as HTMLElement;
    const input = el.querySelector<HTMLInputElement>(`[id="${id}"]`)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  it('says when, what it buys, what it costs, what is carried and whose money it is', async () => {
    const el = await render();
    const next = el.querySelector<HTMLElement>('section[aria-labelledby="next-title"]')!;
    const text = next.textContent!.replace(/\s+/g, ' ');
    expect(text).toContain('2026-05-31');
    expect(text).toContain('the next open day');
    expect(text).toContain('AAA.XETRA');
    expect(text).toContain('1 share');
    expect(text).toContain('one share costs more than the money for it');
    expect(text).toContain('in fees');
    expect(text).toContain('Fees are above 1% of the amount');
    expect(text).toContain('Carried over');
    expect(text).toContain('Real money: you buy at your own broker');
    expect(next.querySelector('app-mode-stamp')!.textContent).toContain('LIVE');
  });

  it('says the standing order, and the least it costs to change money before the rest', async () => {
    const next = {
      ...plan().next!,
      standing_order_by: '2026-05-27',
      minimum_conversion_fee: 1.75,
      conversion_fee: 2.1,
      conversions: 1,
      conversion_charged: true,
      fee_share: 0.023,
    };
    const el = await render(plan({ next }));
    const text = el.querySelector('app-plan-next')!.textContent!.replace(/\s+/g, ' ');
    expect(text).toContain('Your standing order');
    expect(text).toContain('to leave by 2026-05-27 at the latest');
    expect(text).toContain('Stonks never moves money from your bank or card');
    expect(text.indexOf('at least')).toBeGreaterThan(0);
    expect(text.indexOf('at least')).toBeLessThan(text.indexOf('in fees'));
    expect(text).toContain('Together 2.30% of the amount');
    expect(text).toContain('Costs are above 1% of the amount');
    expect(text).not.toContain('Paper does not charge');
  });

  it('adds up the money and puts the real cost beside the planned one (REQ-LEAD-COST-4)', async () => {
    const dates = Array.from({ length: 8 }, (_, i) => ({
      due_date: `2026-0${i + 1}-15`,
      planned: i ? 1.5 : null,
      real: 1.75,
      conversion_unknown: i === 7,
    }));
    const el = await render(
      plan({
        totals: {
          currency: 'EUR',
          deposited: 1600,
          invested: 1500,
          fees: 14,
          waiting: 0,
          carried: 86,
        },
        cost: {
          currency: 'EUR',
          dates,
          cost: 14,
          put_in: 1600,
          share: 0.00875,
          conversion_unknown: true,
        },
      }),
    );
    const money = el.querySelector('app-plan-money')!;
    expect(money.textContent).toContain('1,600.00');
    expect(money.textContent).toContain('0.88% of all money put in');
    expect(money.textContent).toContain('the real cost can be higher');
    expect(money.textContent).not.toContain('Waits for a buy');
    const rows = () => [...money.querySelectorAll('tbody tr')];
    expect(rows().length).toBe(6);
    expect(rows()[0].textContent).toContain('2026-08-15');
    button(el, 'Show all 8 dates').click();
    fixture.detectChanges();
    expect(rows().length).toBe(8);
    expect(rows()[7].textContent).toContain('Not kept');
  });

  const FUND = {
    ticker: 'AAA.XETRA',
    names: 1600,
    largest: 0.051,
    list_as_of: '2026-04-30',
    cap: 0.25,
    problem: null,
    confirmed_at: null,
  };

  it('lets one broad fund be the whole plan after one yes, and takes it back (REQ-PORT-RULE-5)', async () => {
    const el = await render(plan({ whole_fund: FUND }));
    const fund = el.querySelector('app-plan-fund')!;
    expect(fund.textContent).toContain('Names Stonks sees in AAA.XETRA: 1,600');
    expect(fund.textContent).toContain('Your limit for one ticker is 25%');
    button(el, 'Let this fund be the whole plan').click();
    const yes = await nextRequest(http, '/api/plans/pln_1/whole-fund', 'POST');
    expect(yes.request.body).toEqual({ ticker: 'AAA.XETRA', yes: true });
    yes.flush(plan({ whole_fund: { ...FUND, confirmed_at: '2026-05-02T10:00:00Z' } }));
    (await nextRequest(http, '/api/plans/pln_1/dates')).flush(page([]));
    await settle();
    expect(el.querySelector('app-plan-fund')!.textContent).toContain('You said yes on 2026-05-02');
    button(el, 'Take it back').click();
    const no = await nextRequest(http, '/api/plans/pln_1/whole-fund', 'POST');
    expect(no.request.body).toEqual({ ticker: 'AAA.XETRA', yes: false });
    no.flush(plan({ whole_fund: FUND }));
    (await nextRequest(http, '/api/plans/pln_1/dates')).flush(page([]));
    await settle();
  });

  it('offers no yes for a fund that is not broad enough, and says why', async () => {
    const problem = 'it holds 30 names that Stonks can see, fewer than 50';
    const el = await render(plan({ whole_fund: { ...FUND, names: 30, problem } }));
    const fund = el.querySelector('app-plan-fund')!;
    expect(fund.textContent).toContain(problem);
    expect(fund.querySelector('button')).toBeNull();
  });

  it('asks what a date without its money does, with nothing as the default (REQ-LEAD-CASH-4)', async () => {
    const missed = day({ state: 'missed', book: 'real', money_choice: 'asked', lines: [] });
    const el = await render(plan(), [missed]);
    expect(el.textContent).toContain('Without an answer it is skipped.');
    expect(el.textContent).not.toContain('Buy this date after all');
    button(el, 'Wait 5 more trading days').click();
    const req = await nextRequest(http, '/api/plans/pln_1/dates/2026-04-30/money', 'POST');
    expect(req.request.body).toEqual({ choice: 'wait' });
    req.flush(day({ state: 'working', money_choice: 'wait' }));
    (await nextRequest(http, '/api/plans/pln_1')).flush(plan());
    (await nextRequest(http, '/api/plans/pln_1/dates')).flush(page([]));
    await settle();
  });

  it('says which lines came from the broker, not from the person', async () => {
    const [done] = day().lines!;
    const el = await render(plan(), [day({ lines: [{ ...done, from_broker_sync: true }] })]);
    expect(el.textContent).toContain('From your broker');
    expect(el.textContent).not.toContain('Entered by you');
  });

  it('stamps a simulated plan as paper', async () => {
    const el = await render(plan({ next_book: 'paper', money: 'paper' }));
    const next = el.querySelector<HTMLElement>('section[aria-labelledby="next-title"]')!;
    expect(next.textContent).toContain('Paper money');
    expect(next.querySelector('app-mode-stamp')!.textContent).toContain('PAPER');
  });

  it('labels what you typed as entered by you and lets you mark an open line', async () => {
    const el = await render();
    const dates = el.querySelector<HTMLElement>('section[aria-labelledby="dates-title"]')!;
    expect(dates.textContent).toContain('Entered by you');
    const skip = [...dates.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent?.trim() === 'Skipped',
    )!;
    skip.click();
    const req = await nextRequest(
      http,
      '/api/plans/pln_1/dates/2026-04-30/lines/BBB.XETRA',
      'POST',
    );
    expect(req.request.body).toEqual({ mark: 'skipped' });
    req.flush(day().lines![1]);
    (await nextRequest(http, '/api/plans/pln_1')).flush(plan());
    (await nextRequest(http, '/api/plans/pln_1/dates')).flush(page([day()]));
    await tick();
  });

  it('offers no mark to a person who may not manage plans', async () => {
    vi.spyOn(TestBed.inject(SessionService), 'can').mockReturnValue(false);
    const el = await render();
    const dates = el.querySelector<HTMLElement>('section[aria-labelledby="dates-title"]')!;
    const marks = [...dates.querySelectorAll<HTMLButtonElement>('button')].filter((b) =>
      ['Done', 'Changed', 'Skipped'].includes(b.textContent!.trim()),
    );
    expect(marks.length).toBe(3);
    expect(marks.every((b) => b.disabled)).toBe(true);
  });

  it('sends what you paid with the currency of the plan', async () => {
    const el = await render();
    button(el.querySelector('app-plan-dates')!, 'Done').click();
    await settle();
    type('mark-price-BBB.XETRA', '41.5');
    button(el.querySelector('.mark')!, 'Save').click();
    const url = '/api/plans/pln_1/dates/2026-04-30/lines/BBB.XETRA';
    const req = await nextRequest(http, url, 'POST');
    expect(req.request.body).toEqual({
      mark: 'done',
      price: 41.5,
      shares: null,
      fee: null,
      currency: 'EUR',
    });
    req.flush(day().lines![1]);
    (await nextRequest(http, '/api/plans/pln_1')).flush(plan());
    (await nextRequest(http, '/api/plans/pln_1/dates')).flush(page([day()]));
    await settle();
  });

  it('pauses with one tap and a confirm', async () => {
    const el = await render();
    const pause = [...el.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent?.trim() === 'Pause',
    )!;
    pause.click();
    const req = await nextRequest(http, '/api/plans/pln_1/actions', 'POST');
    expect(req.request.body).toEqual({ action: 'pause' });
    req.flush(plan({ status: 'paused' }));
    (await nextRequest(http, '/api/plans/pln_1/dates')).flush(page([day()]));
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('This plan is paused');
  });

  const button = (el: HTMLElement, text: string) =>
    [...el.querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent?.replace(/\s+/g, ' ').trim().startsWith(text),
    )!;

  const settle = async () => {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  };

  it('names what it stopped buying, why, and that nothing replaces it (REQ-LEAD-PLAN-11)', async () => {
    const el = await render(
      plan({
        stops: [
          {
            ticker: 'BBB.XETRA',
            kind: 'delisted',
            reason: 'it left the exchange on 2026-05-02',
            since: '2026-05-02',
            kept: 80,
          },
        ],
        halts: ['The portfolio fell 20% from its peak'],
      }),
    );
    const stops = el.querySelector('section[aria-labelledby="stops-title"]')!;
    expect(stops.textContent).toContain('it left the exchange on 2026-05-02');
    expect(stops.textContent).toContain('never picks something else for you');
    expect(stops.textContent).toContain('80.00');
    expect(el.textContent).toContain('Trading is stopped, so this plan buys nothing');
  });

  it('takes a yes to a paper list that asked first', async () => {
    const waiting = day({ state: 'reminded', book: 'paper', answer: 'waiting' });
    const el = await render(plan({ next_book: 'paper', money: 'paper' }), [waiting]);
    expect(el.textContent).toContain('Waits for your yes');
    button(el, 'Yes, buy it').click();
    const req = await nextRequest(http, '/api/plans/pln_1/dates/2026-04-30/answer', 'POST');
    expect(req.request.body).toEqual({ yes: true });
    req.flush(day({ state: 'bought', book: 'paper', answer: 'approved' }));
    (await nextRequest(http, '/api/plans/pln_1')).flush(plan());
    (await nextRequest(http, '/api/plans/pln_1/dates')).flush(page([]));
    await settle();
  });

  it('never says a list is bought while the yes still waits for a run', async () => {
    const said = vi.spyOn(TestBed.inject(ToastService), 'success');
    const waiting = day({ state: 'reminded', book: 'paper', answer: 'waiting' });
    const el = await render(plan({ next_book: 'paper', money: 'paper' }), [waiting]);
    button(el, 'Yes, buy it').click();
    const req = await nextRequest(http, '/api/plans/pln_1/dates/2026-04-30/answer', 'POST');
    req.flush(day({ state: 'working', book: 'paper', answer: 'approved' }));
    (await nextRequest(http, '/api/plans/pln_1')).flush(plan());
    (await nextRequest(http, '/api/plans/pln_1/dates')).flush(page([]));
    await settle();
    expect(said).toHaveBeenCalledExactlyOnceWith(
      'Your yes is kept. The list is bought at the next run.',
    );
  });

  it('asks whether typed shares are from before a split (REQ-LEAD-PLAN-12)', async () => {
    const el = await render();
    button(el.querySelector('app-plan-dates')!, 'Changed').click();
    fixture.detectChanges();
    const path = '/api/plans/pln_1/dates/2026-04-30/lines/BBB.XETRA';
    type('mark-shares-BBB.XETRA', '2');
    type('mark-price-BBB.XETRA', '400');
    fixture.detectChanges();
    button(el.querySelector('.mark')!, 'Save').click();
    (await nextRequest(http, path, 'POST')).flush(
      {
        status: 409,
        title: 'Old shares or new shares?',
        detail: 'split',
        code: 'plan_split_question',
        split: { ticker: 'BBB.XETRA', factor: 4, old_shares: 2, new_shares: 8 },
      },
      { status: 409, statusText: 'Conflict' },
    );
    await settle();
    expect(el.textContent).toContain('Is that from before the split?');
    const before = button(el, 'Yes, from before');
    expect(before.textContent).toContain('store 8 at');
    expect(before.textContent).toContain('100.00');
    expect(button(el, 'No, after it').textContent).toContain('store 2 at');
    before.click();
    const req = await nextRequest(http, path, 'POST');
    expect(req.request.body).toEqual({
      mark: 'changed',
      price: 400,
      shares: 2,
      fee: null,
      currency: 'EUR',
      counted: 'old',
    });
    req.flush(day().lines![1]);
    (await nextRequest(http, '/api/plans/pln_1')).flush(plan());
    (await nextRequest(http, '/api/plans/pln_1/dates')).flush(page([day()]));
    await settle();
  });

  it('suggests a full rebalance past the band, with its cost, and never sells', async () => {
    const el = await render(
      plan({
        drift: {
          largest: 0.12,
          band: 0.05,
          suggest: true,
          weights: [
            { ticker: 'AAA.XETRA', target: 0.6, now: 0.72 },
            { ticker: 'BBB.XETRA', target: 0.4, now: 0.28 },
          ],
        },
      }),
    );
    expect(el.textContent).toContain('The mix has drifted');
    button(el, 'See the trades').click();
    const line = { price: 100, value: 300, quantity: 3, skipped: null, tax: null };
    (await nextRequest(http, '/api/plans/pln_1/rebalance')).flush({
      drift: { largest: 0.12, band: 0.05, suggest: true, weights: [] },
      trades: {
        portfolio_id: 'pf_1',
        total_cost: 2.4,
        max_drift_after: 0.004,
        tax_total: null,
        lines: [
          { ...line, ticker: 'AAA.XETRA', side: 'sell' },
          { ...line, ticker: 'BBB.XETRA', side: 'buy' },
        ],
      },
      targets: {},
      tax_known: false,
    });
    await settle();
    const mix = el.querySelector('app-plan-mix')!.textContent!.replace(/\s+/g, ' ');
    expect(mix).toContain('Sell 3');
    expect(mix).toContain('2.40');
    expect(mix).toContain('Not known for shares you bought yourself');
    expect(mix).toContain('A plan never sells by itself.');
    http.expectNone((r) => r.method === 'POST');
  });

  it('shows a drafted change against today and makes it only when asked (REQ-LEAD-EASE-3)', async () => {
    const now = plan({ next_book: 'real' });
    const el = await render({
      ...now,
      drafts: [
        {
          id: 'pld_1',
          plan_id: 'pln_1',
          action: 'change',
          terms: { ...now.terms, amount: 900 },
          status: 'open',
          created_by: 'the assistant',
          created_at: '2026-05-01T10:00:00Z',
        },
      ],
    });
    const draft = el.querySelector('app-plan-drafts')!;
    expect(draft.textContent).toContain('Drafted by the assistant');
    expect(draft.textContent).toContain('200.00');
    expect(draft.textContent).toContain('900.00');
    expect(draft.querySelector('app-mode-stamp')!.textContent).toContain('LIVE');
    button(el, 'Make this change').click();
    const req = await nextRequest(http, '/api/plans/pln_1/drafts/pld_1/apply', 'POST');
    req.flush(plan({ terms: { ...now.terms, amount: 900 }, drafts: [] }));
    (await nextRequest(http, '/api/plans/pln_1/dates')).flush(page([]));
    await settle();
    expect(el.querySelector('app-plan-drafts')).toBeNull();
  });

  it('names what is missing before it may buy at the broker (REQ-LEAD-PLAN-3)', async () => {
    const paper = { ...plan().terms, acts: 'auto' as const };
    const broker = {
      paper_days: 4,
      paper_days_needed: 20,
      missing: ['4 of 20 paper days done', 'link the account'],
      live: false,
    };
    const el = await render(plan({ terms: paper, next_book: 'paper', money: 'paper', broker }));
    expect(el.textContent).toContain('Paper days: 4 of 20');
    expect(el.textContent).toContain('link the account');
    button(el, 'Change how it works').click();
    fixture.detectChanges();
    expect(el.querySelector('app-plan-change')!.textContent).not.toContain('At my broker');
  });

  it('changes how it acts with a preview first', async () => {
    const el = await render();
    button(el, 'Change how it works').click();
    fixture.detectChanges();
    el.querySelector<HTMLInputElement>('input[name="plan-change-acts"][value="ask"]')!.click();
    fixture.detectChanges();
    await tick(PREVIEW_DEBOUNCE_MS + 20);
    const ask = await nextRequest(http, '/api/plans/preview', 'POST');
    expect(ask.request.body).toMatchObject({ plan_id: 'pln_1', acts: 'ask' });
    ask.flush({ next: null, saving: [], limits: [], buyable: null, problems: ['not here'] });
    await settle();
    expect(el.textContent).toContain('Not possible yet: not here');
    button(el, 'Save the change').click();
    const req = await nextRequest(http, '/api/plans/pln_1', 'PUT');
    expect(req.request.body).toEqual({ ...plan().terms, acts: 'ask', broker_plan: false });
    req.flush(
      { status: 409, title: 'Conflict', detail: 'use a portfolio of its own' },
      { status: 409, statusText: 'Conflict' },
    );
    await settle();
    expect(el.querySelector('#plan-change-error')!.textContent).toContain(
      'use a portfolio of its own',
    );
  });

  it('swaps a ticker it stopped buying for another one (REQ-LEAD-PLAN-11)', async () => {
    const el = await render();
    button(el, 'Change how it works').click();
    fixture.detectChanges();
    expect(tickerChips(el, 'plan-change-ticker-0')).toEqual(['AAA.XETRA']);
    const share = (n: number) => el.querySelector<HTMLInputElement>(`#plan-change-share-${n}`)!;
    expect([share(0).value, share(1).value]).toEqual(['60', '40']);
    el.querySelector<HTMLButtonElement>('button[aria-label="Remove ticker 1"]')!.click();
    fixture.detectChanges();
    expect(el.querySelector('#plan-change-mix-error')).toBeNull(); // not while typing
    button(el, 'Save the change').click();
    fixture.detectChanges();
    expect(el.querySelector('#plan-change-mix-error')!.textContent).toContain(
      'The shares must add up to 100%.',
    );
    expect(share(1).getAttribute('aria-describedby')).toBe('plan-change-mix-error');
    http.expectNone((r) => r.method === 'PUT');
    button(el, 'Add a ticker').click();
    fixture.detectChanges();
    setTickers(fixture, 'plan-change-ticker-2', ['CCC.XETRA']);
    share(2).value = '60';
    share(2).dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(el.querySelector('#plan-change-mix-error')).toBeNull();
    button(el, 'Save the change').click();
    const req = await nextRequest(http, '/api/plans/pln_1', 'PUT');
    expect(req.request.body).toEqual({
      ...plan().terms,
      broker_plan: false,
      target: { kind: 'mix', weights: { 'BBB.XETRA': 0.4, 'CCC.XETRA': 0.6 } },
    });
    req.flush(plan());
    await settle();
    http.match((r) => r.url.startsWith('/api/plans/')).forEach((r) => r.flush([]));
  });

  it('replays the plan beside the same money in cash', async () => {
    const el = await render();
    button(el, 'Replay the past').click();
    const out = { deposited: 2400, return_is_yearly: true, worst_fall: -0.12 };
    (await nextRequest(http, '/api/plans/pln_1/replay')).flush({
      start: '2025-01-31',
      end: '2026-01-31',
      dates: 12,
      invested: 2380,
      fees: 12,
      carried: 20,
      plan: { ...out, name: 'plan', value: 2600, money_return: 0.081 },
      cash: { ...out, name: 'cash', value: 2400, money_return: 0, worst_fall: 0 },
      benchmark: null,
      start_months: {
        tried: 48,
        dates: 24,
        return_is_yearly: true,
        worst: { month: '2022-01', money_return: 0.012, lump_sum_better: false },
        best: { month: '2023-10', money_return: 0.194, lump_sum_better: true },
        lump_sum_better: 31,
        note: 'Putting the whole amount in at once has often done better.',
      },
      curve: [],
      notes: [
        'Past prices, with splits and dividends counted in. The past does not say what comes next.',
      ],
    });
    await settle();
    const rows = [...el.querySelectorAll('app-plan-replay tbody tr')].map((r) =>
      r.textContent!.replace(/\s+/g, ' '),
    );
    expect(rows).toHaveLength(2);
    expect(rows[0]).toContain('This plan');
    expect(rows[0]).toContain('8.1%');
    expect(rows[1]).toContain('Kept in cash');
    const starts = el.querySelector('app-plan-replay .starts')!.textContent!.replace(/\s+/g, ' ');
    expect(starts).toContain('January 2022 1.2%');
    expect(starts).toContain('October 2023 19.4%');
    expect(starts).toContain('31 of 48 months');
    expect(starts).toContain('Putting the whole amount in at once');
  });

  it('replays a plan on a strategy as a counted test with its deposits', async () => {
    const jobs = TestBed.inject(JobsService);
    const track = vi.spyOn(jobs, 'track').mockReturnValue({
      jobId: 'job_1',
      event: signal(null),
      status: signal('running'),
      progress: signal(0.5),
      message: signal(null),
      error: signal(null),
      errorDetail: signal(null),
      done: signal(false),
      finished: Promise.resolve({ status: 'succeeded' }),
      stop: () => undefined,
    } as unknown as ReturnType<JobsService['track']> & JobHandle);
    const terms = {
      ...plan().terms,
      target: { kind: 'strategy' as const, strategy_id: 'momentum_1' },
    };
    const el = await render(plan({ terms }));
    expect(el.querySelector('app-plan-replay')!.textContent).toContain(
      'counts as one more look at its results',
    );
    button(el, 'Replay the past').click();
    const asked = await nextRequest(http, '/api/plans/pln_1/replay', 'POST');
    expect(asked.request.body.start).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    asked.flush({ id: 'job_1', kind: 'backtest', status: 'queued', progress: 0 });
    const out = { name: 'x', deposited: 1200, return_is_yearly: false, worst_fall: -0.05 };
    (await nextRequest(http, '/api/lab/backtests/job_1/result')).flush({
      start: '2025-01-15',
      end: '2025-06-30',
      checks: { asked_end: '2026-01-31', n_checks: 3 },
      benchmark: null,
      money: {
        deposits: 6,
        strategy: { ...out, value: 1290, money_return: 0.075 },
        cash: { ...out, value: 1200, money_return: 0, worst_fall: 0 },
        benchmark: null,
      },
    });
    await settle();
    expect(track).toHaveBeenCalledWith('job_1', expect.anything());
    const text = el.querySelector('app-plan-replay')!.textContent!.replace(/\s+/g, ' ');
    expect(text).toContain('Dates worked: 6');
    expect(text).toContain('7.5%');
    expect(text).toContain('Later months are kept back for the final check of the strategy.');
    expect(el.querySelector('app-plan-replay .starts')).toBeNull();
  });

  it('reads in Greek', async () => {
    await loadGreek();
    activeLanguage.set('el');
    const el = await render();
    const text = el.textContent!;
    expect(text).toContain('Επόμενη ημερομηνία');
    expect(text).toContain('Μεταφέρθηκαν');
    expect(text).toContain('Πραγματικά χρήματα');
    expect(text).toContain('Καταχωρίστηκε από εσάς');
  });
});
