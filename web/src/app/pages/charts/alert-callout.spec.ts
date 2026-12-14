import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { AlertTriggerView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { trigger } from '../../../testing/alert-trigger-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { AlertCallout } from './alert-callout';

describe('AlertCallout (REQ-UX-XAREA-5)', () => {
  let http: HttpTestingController;
  let mayTrade = true;

  beforeEach(() => {
    mayTrade = true;
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    vi.spyOn(TestBed.inject(SessionService), 'can').mockImplementation(() => mayTrade);
  });

  afterEach(() => http.verify());

  async function render(answer: Partial<AlertTriggerView> | number) {
    const fixture = TestBed.createComponent(AlertCallout);
    fixture.componentRef.setInput('alert', 'price.12');
    fixture.componentRef.setInput('ticker', 'UP.US');
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/alert-triggers/price.12');
    expect(req.request.urlWithParams).toContain('ticker=UP.US');
    if (typeof answer === 'number') {
      req.flush({ detail: 'not there' }, { status: answer, statusText: 'Refused' });
    } else req.flush(trigger(answer));
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('says what the notification said and marks the rule that fired', async () => {
    const el = await render({});
    expect(el.querySelector('h2')?.textContent).toBe('UP.US rose above 250 (breakout)');
    expect(el.textContent).toContain('It closed at 251.5 on the close of 2026-04-01.');
    expect(el.querySelector('mark')?.textContent?.trim()).toBe('breakout: Rises above US$250.00');
    // The alert's price and the latest close, each with its own day.
    const then = el.querySelector('[data-fact="alert"]')!.textContent!;
    const now = el.querySelector('[data-fact="last"]')!.textContent!;
    expect(then).toContain('US$251.50');
    expect(then).toContain('close of 2026-04-01');
    expect(then).toContain('alert sent');
    expect(now).toContain('US$260.25');
  });

  it('opens an order ticket with the ticker and the alert, nothing else', async () => {
    const el = await render({});
    const links = [...el.querySelectorAll('a')];
    const place = links.find((a) => a.textContent?.trim() === 'Place order')!;
    expect(place.getAttribute('href')).toBe('/orders/new?ticker=UP.US&alert=price.12');
  });

  it('offers no order to someone who may not trade', async () => {
    mayTrade = false;
    const el = await render({});
    expect(el.textContent).not.toContain('Place order');
  });

  it('never shows a rule changed or deleted since as the one that fired', async () => {
    const changed = await render({ rule_state: 'changed', condition: null, level: null });
    expect(changed.querySelector('mark')?.textContent).toContain('You changed this price alert');
    const gone = await render({ rule_state: 'deleted', condition: null, level: null });
    expect(gone.querySelector('mark')?.textContent).toContain('You deleted this price alert');
  });

  it('links the other new names of a screen alert and the screen itself', async () => {
    const el = await render({
      kind: 'screen',
      ref: 'screen.3',
      rule_name: 'Value',
      screen_id: 'scr_1',
      tickers: ['UP.US', 'DOWN.US'],
    });
    const hrefs = [...el.querySelectorAll('a')].map((a) => a.getAttribute('href'));
    expect(hrefs).toContain('/charts/DOWN.US?alert=screen.3');
    expect(hrefs).toContain('/screener?screen=scr_1');
    expect(el.querySelector('mark')?.textContent).toContain('Screen: Value');
  });

  it('links the strategy of a signal', async () => {
    const el = await render({ kind: 'signal', rule_name: 'Momentum', strategy_id: 'momentum_1' });
    expect(el.querySelector('a[href="/strategies/momentum_1"]')).not.toBeNull();
    expect(el.querySelector('mark')?.textContent).toContain('Strategy: Momentum');
  });

  it("says No access for someone else's alert, with no facts (REQ-UX-NAV-13)", async () => {
    const el = await render(404);
    expect(el.textContent).toContain('No access');
    expect(el.textContent).not.toContain('UP.US');
  });
});
