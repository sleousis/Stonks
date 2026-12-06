import { provideHttpClientTesting, HttpTestingController } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import type { RetirementChoiceView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { RetiredHoldingsCard, heldWords } from './retired-holdings-card';

const CHOICE: RetirementChoiceView = {
  id: 'rc_1',
  strategy_id: 'bh_up',
  strategy_name: 'Buy and hold',
  portfolio_id: 'pf_1',
  portfolio_name: 'Main',
  tickers: ['UP.US', 'MSFT.US'],
  asked_at: '2026-12-01T10:00:00Z',
  reminded_at: null,
  choice: null,
  answered_at: null,
};

describe('RetiredHoldingsCard (REQ-STRAT-XA-2)', () => {
  let fixture: ComponentFixture<RetiredHoldingsCard>;
  let http: HttpTestingController;

  async function render(choices: RetirementChoiceView[], canTrade = true) {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'signedIn').mockReturnValue(true);
    vi.spyOn(session, 'can').mockReturnValue(canTrade);
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    fixture = TestBed.createComponent(RetiredHoldingsCard);
    fixture.detectChanges();
    (await nextRequest(http, '/api/retirement-choices')).flush(page(choices));
    await settle();
    return fixture.nativeElement as HTMLElement;
  }

  async function settle() {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  afterEach(() => http.verify());

  it('shows nothing while no question is open', async () => {
    const el = await render([]);
    expect(el.querySelector('section')).toBeNull();
  });

  it('asks the owner and sends the answer', async () => {
    const el = await render([CHOICE]);
    expect(el.textContent).toContain('Buy and hold holds UP.US and MSFT.US in Main');
    const sell = [...el.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('Sell at the next run'),
    )!;
    sell.click();
    const answer = await nextRequest(http, '/api/retirement-choices/rc_1/answer', 'POST');
    expect(answer.request.body).toEqual({ choice: 'exit' });
    answer.flush({ ...CHOICE, choice: 'exit', answered_at: '2026-12-02T10:00:00Z' });
    (await nextRequest(http, '/api/retirement-choices')).flush(page([]));
    await settle();
    expect(el.querySelector('section')).toBeNull();
  });

  it('shows a viewer the question with no buttons', async () => {
    const el = await render([CHOICE], false);
    expect(el.querySelector('section')).not.toBeNull();
    expect(el.querySelectorAll('button').length).toBe(0);
  });

  it('names the tickers in words', () => {
    expect(heldWords(['A'])).toBe('A');
    expect(heldWords(['A', 'B', 'C'])).toBe('A, B and C');
    expect(heldWords(['A', 'B', 'C', 'D'])).toBe('A, B and 2 more');
  });
});
