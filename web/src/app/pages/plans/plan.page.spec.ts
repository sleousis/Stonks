import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { PlanDateView, PlanView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { activeLanguage } from '../../core/i18n/language';
import { loadGreek } from '../../core/i18n/translate';
import { nextRequest, page, tick } from '../../../testing/http';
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
      runs_as: 'remind',
    },
    money: 'real',
    skip_date: null,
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

  it('stamps a simulated plan as paper', async () => {
    const el = await render(plan({ money: 'paper' }));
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
    await render();
    const planPage = fixture.componentInstance;
    const [, open] = day().lines!;
    planPage.startMark(day(), open, 'done');
    planPage.patchMark('price', '41.5');
    const saved = planPage.saveMark(plan());
    const url = '/api/plans/pln_1/dates/2026-04-30/lines/BBB.XETRA';
    const req = await nextRequest(http, url, 'POST');
    expect(req.request.body).toEqual({
      mark: 'done',
      price: 41.5,
      shares: null,
      fee: null,
      currency: 'EUR',
    });
    req.flush(open);
    await saved;
    (await nextRequest(http, '/api/plans/pln_1')).flush(plan());
    (await nextRequest(http, '/api/plans/pln_1/dates')).flush(page([day()]));
    await tick();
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
