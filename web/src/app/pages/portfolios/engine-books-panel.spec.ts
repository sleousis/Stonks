import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import type { EngineBookView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { nextRequest, tick } from '../../../testing/http';
import { EngineBooksPanel } from './engine-books-panel';

function engineBook(over: Partial<EngineBookView> = {}): EngineBookView {
  return {
    id: 'bars_paper',
    portfolio_id: 'pf_1',
    portfolio_name: 'Intraday paper',
    currency: 'USD',
    mode: 'paper',
    live: false,
    strategies: ['intraday_orb'],
    broker: 'simulated',
    tickers: null,
    running: true,
    delayed_data: false,
    stopped: false,
    pnl: 125.5,
    day_return: 0.0042,
    pnl_at: '2026-12-07T15:30:00Z',
    open_orders: [
      {
        client_id: 'c1',
        ticker: 'AAPL.US',
        side: 'buy',
        quantity: 10,
        status: 'submitted',
        created_at: '2026-12-07T15:29:00Z',
      },
    ],
    halts: [],
    ...over,
  };
}

/** REQ-ADV-IMON-8: a trader sees and stops their own engine book on the portfolio page. */
describe('EngineBooksPanel', () => {
  let fixture: ComponentFixture<EngineBooksPanel>;
  let controller: HttpTestingController;
  let allowed: boolean;

  beforeEach(() => {
    allowed = true;
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockImplementation(() => allowed);
    vi.spyOn(session, 'whyNot').mockImplementation(() =>
      allowed ? null : 'Traders and admins only.',
    );
  });

  afterEach(() => controller.verify());

  async function render(items: EngineBookView[], enabled = true) {
    fixture = TestBed.createComponent(EngineBooksPanel);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/stream/engine-books')).flush({
      engine_enabled: enabled,
      items,
    });
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function button(root: Element, text: string) {
    return [...root.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!;
  }

  it('shows nothing when no portfolio of yours has an engine book', async () => {
    const el = await render([]);
    expect(el.querySelector('section')).toBeNull();
  });

  it("shows each book's state, intraday P&L and open orders", async () => {
    const el = await render([engineBook()]);
    const card = el.querySelector('.engine-book')!;
    expect(card.textContent).toContain('bars_paper');
    expect(card.textContent).toContain('Intraday paper');
    expect(card.textContent).toContain('PAPER');
    expect(card.textContent).toContain('Running');
    expect(card.textContent).toContain('125.50');
    expect(card.textContent).toContain('AAPL.US');
    expect(card.textContent).toContain('buy');
  });

  it('stamps a real-money book LIVE', async () => {
    const el = await render([engineBook({ id: 'bars_live', live: true, mode: 'auto' })]);
    const card = el.querySelector('.engine-book')!;
    expect(card.querySelector('app-mode-stamp')!.textContent).toContain('LIVE');
    expect(card.classList).toContain('live-frame');
  });

  it("stamps another person's real-money book LIVE, with its currency and never an id", async () => {
    // An admin sees every engine book; the portfolio list holds only their own.
    const el = await render([
      engineBook({
        id: 'bob_bars',
        portfolio_id: 'pf_bob',
        portfolio_name: null,
        live: true,
        mode: 'auto',
        currency: 'EUR',
        open_orders: [],
        open_orders_count: 3,
      }),
    ]);
    const card = el.querySelector('.engine-book')!;
    expect(card.querySelector('app-mode-stamp')!.textContent).toContain('LIVE');
    expect(card.classList).toContain('live-frame');
    expect(card.textContent).toContain('+€125.50');
    expect(card.textContent).toContain('A portfolio of someone else');
    expect(card.textContent).not.toContain('pf_bob');
    // Only how many orders are open: never that there are none.
    expect(card.textContent).toContain('3 open orders');
    expect(card.textContent).not.toContain('No open orders.');
    button(card, 'Stop this engine book').click();
    fixture.detectChanges();
    const sheet = el.querySelector('#stop-engine-book-message')!;
    expect(sheet.textContent).not.toContain('pf_bob');
  });

  it('labels a paper book that runs on delayed data', async () => {
    const el = await render([engineBook({ delayed_data: true })]);
    expect(el.textContent).toContain('Delayed data');
  });

  it('says when the engine is off', async () => {
    const el = await render([engineBook({ running: false })], false);
    expect(el.textContent).toContain(
      'Intraday trading is turned off, so these books trade nothing today.',
    );
  });

  it('lists the halts in force and links to resume a stopped book', async () => {
    const el = await render([
      engineBook({
        stopped: true,
        halts: [
          { id: 7, kind: 'kill_switch', halt: 'all', scope: 'portfolio', reason: 'too fast' },
        ],
      }),
    ]);
    const card = el.querySelector('.engine-book')!;
    expect(card.textContent).toContain('Stopped');
    expect(card.textContent).toContain('too fast');
    const link = card.querySelector<HTMLAnchorElement>('a[href="/ops/halts"]');
    expect(link?.textContent).toContain('Resume');
    expect(button(card, 'Stop this engine book')).toBeUndefined();
  });

  it('stops a book with a reason', async () => {
    const el = await render([engineBook()]);
    button(el, 'Stop this engine book').click();
    fixture.detectChanges();
    const form = el.querySelector<HTMLFormElement>('#stop-engine-book-form')!;
    const submit = button(form, 'Stop book');
    expect(submit.disabled).toBe(true);
    const reason = el.querySelector<HTMLTextAreaElement>('#stop-engine-book-reason')!;
    reason.value = 'odd fills';
    reason.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(submit.disabled).toBe(false);
    form.dispatchEvent(new Event('submit'));
    const req = await nextRequest(controller, '/api/stream/engine-books/bars_paper/stop', 'POST');
    expect(req.request.body).toEqual({ reason: 'odd fills' });
    req.flush(engineBook({ stopped: true }));
    (await nextRequest(controller, '/api/stream/engine-books')).flush({
      engine_enabled: true,
      items: [engineBook({ stopped: true })],
    });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('#stop-engine-book-form')).toBeNull();
    expect(el.querySelector('.engine-book')!.textContent).toContain('Stopped');
  });

  it('shows no Stop without the right to stop trading, and says who may', async () => {
    allowed = false;
    const el = await render([engineBook()]);
    expect(button(el, 'Stop this engine book')).toBeUndefined();
    expect(el.querySelector('.permission-note')!.textContent).toContain('Stop this engine book:');
  });

  it('shows an error with a retry when the books do not load', async () => {
    fixture = TestBed.createComponent(EngineBooksPanel);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/stream/engine-books')).flush(
      { detail: 'boom' },
      { status: 500, statusText: 'Server Error' },
    );
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('Could not load your engine books');
  });
});
