import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { BuyableView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ToastService } from '../../core/notify/toast.service';
import { nextRequest, tick } from '../../../testing/http';
import { BuyCheck } from './buy-check';

const BLOCKED: BuyableView = {
  checked: true,
  buyable: false,
  asked: 9,
  blocked: 7,
  names: ['A', 'B', 'C', 'D', 'E'].map((t) => ({ ticker: `${t}.US`, reason: 'no document' })),
};

describe('BuyCheck', () => {
  let fixture: ComponentFixture<BuyCheck>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(BuyCheck);
  });

  afterEach(() => http.verify());

  const text = () => (fixture.nativeElement as HTMLElement).textContent!.replace(/\s+/g, ' ');

  it('names up to five, each with its reason, and how many more there are', () => {
    fixture.componentRef.setInput('answer', BLOCKED);
    fixture.detectChanges();
    expect(text()).toContain('You may not buy 7 of these with real money');
    expect(fixture.nativeElement.querySelectorAll('li')).toHaveLength(5);
    expect(text()).toContain('And 2 more.');
    expect(text()).toContain('You can still try it on paper.');
  });

  it('says a real-money plan refuses it', () => {
    fixture.componentRef.setInput('answer', BLOCKED);
    fixture.componentRef.setInput('real', true);
    fixture.detectChanges();
    expect(text()).toContain('A plan with real money takes only what you may buy.');
    expect(text()).not.toContain('try it on paper');
  });

  it('asks for the tickers, with the portfolio whose rules answer', async () => {
    fixture.componentRef.setInput('tickers', ['A.US', 'B.US']);
    fixture.componentRef.setInput('portfolioId', 'pf_1');
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/buyable');
    expect(req.request.urlWithParams).toContain('tickers=A.US');
    expect(req.request.urlWithParams).toContain('portfolio_id=pf_1');
    req.flush({ checked: true, buyable: true, asked: 2, blocked: 0, names: [] });
    await tick();
    fixture.detectChanges();
    expect(text()).toContain('You may buy all of it with real money.');
  });

  it('points to the account profile when Stonks does not know enough', () => {
    fixture.componentRef.setInput('answer', { checked: false, not_checked: 'say where' });
    fixture.detectChanges();
    const link = fixture.nativeElement.querySelector('a') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe('/going-live#account-profile');
  });

  it('stays quiet when the check fails: the order meets the same rules', async () => {
    const toast = vi.spyOn(TestBed.inject(ToastService), 'error');
    fixture.componentRef.setInput('strategyId', 'mom');
    fixture.detectChanges();
    (await nextRequest(http, '/api/buyable')).flush(
      { status: 503, title: 'Busy', detail: 'busy' },
      { status: 503, statusText: 'Busy' },
    );
    await tick();
    fixture.detectChanges();
    expect(text().trim()).toBe('');
    expect(toast).not.toHaveBeenCalled();
  });
});
