import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { nextRequest, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import type { PortfolioLimitsView, RiskPolicy } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { PortfolioLimitsSheet } from './portfolio-limits-sheet';

const MAIN = book({ id: 'pf_1', name: 'Main' });
const URL = '/api/portfolios/pf_1/risk-limits';

const RISK: RiskPolicy = {
  enabled: true,
  max_weight_per_ticker: 0.25,
  max_open_positions: 10,
  cash_buffer_fraction: 0.05,
  min_order_notional: 100,
};

function view(mine: Record<string, unknown>, ignored: string[] = []): PortfolioLimitsView {
  return {
    portfolio_id: 'pf_1',
    system: RISK,
    owner: {},
    mine,
    effective: { ...RISK, ...mine },
    ignored,
  } as PortfolioLimitsView;
}

describe('PortfolioLimitsSheet (REQ-ACCT-PF-6)', () => {
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function opened(limits = view({})) {
    const fixture = TestBed.createComponent(PortfolioLimitsSheet);
    fixture.detectChanges();
    void fixture.componentInstance.open(MAIN);
    (await nextRequest(controller, URL)).flush(limits);
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const type = (id: string, value: string) => {
      const input = el.querySelector<HTMLInputElement>(id)!;
      input.value = value;
      input.dispatchEvent(new Event('input'));
      fixture.detectChanges();
    };
    const submit = () => {
      el.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }));
      fixture.detectChanges();
    };
    return { fixture, el, type, submit };
  }

  it("shows this portfolio's own limits next to what it follows", async () => {
    const { el } = await opened(view({ max_open_positions: 5 }));
    expect(el.textContent).toContain('Limits of Main');
    expect(el.querySelector<HTMLInputElement>('#book-limit-max_open_positions')!.value).toBe('5');
    expect(el.querySelector<HTMLInputElement>('#book-limit-max_weight_per_ticker')!.value).toBe('');
    expect(el.querySelector('#book-limit-max_weight_per_ticker-hint')!.textContent).toContain(
      '25.0%',
    );
    expect(el.querySelector('.callout')).toBeNull();
  });

  it('asks why, then saves percents as fractions and keeps limits it does not show', async () => {
    const { el, type, submit, fixture } = await opened(
      view({ max_weight_per_asset_class: { crypto: 0.1 } }),
    );
    type('#book-limit-max_weight_per_ticker', '10');
    submit();
    expect(el.textContent).toContain('Say why, in a few words.');
    controller.expectNone({ method: 'PUT', url: URL });
    type('#book-limits-reason', 'small bets only');
    submit();
    const req = await nextRequest(controller, URL, 'PUT');
    expect(req.request.body).toEqual({
      limits: { max_weight_per_asset_class: { crypto: 0.1 }, max_weight_per_ticker: 0.1 },
      reason: 'small bets only',
    });
    req.flush(view({ max_weight_per_ticker: 0.1 }));
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('form')).toBeNull();
  });

  it('stays open and says so when a limit is looser than the ones above it', async () => {
    const { el, type, submit, fixture } = await opened();
    type('#book-limit-max_open_positions', '50');
    type('#book-limits-reason', 'more names');
    submit();
    (await nextRequest(controller, URL, 'PUT')).flush(
      view({ max_open_positions: 50 }, ['max_open_positions']),
    );
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.callout')?.textContent).toContain(
      'Looser than the limits this portfolio already follows, so it changes nothing: Open positions.',
    );
  });

  it('names a wrong value on its own field and sends nothing', async () => {
    const { el, type, submit } = await opened();
    type('#book-limit-cash_buffer_fraction', '150');
    type('#book-limits-reason', 'more cash');
    submit();
    const field = el.querySelector<HTMLInputElement>('#book-limit-cash_buffer_fraction')!;
    expect(field.getAttribute('aria-invalid')).toBe('true');
    expect(el.querySelector('#' + field.getAttribute('aria-describedby'))?.textContent).toContain(
      'Cash to keep is a percent, at most 100.',
    );
    controller.expectNone({ method: 'PUT', url: URL });
  });

  it('a failed load offers a retry, never an empty form', async () => {
    const fixture = TestBed.createComponent(PortfolioLimitsSheet);
    fixture.detectChanges();
    void fixture.componentInstance.open(MAIN);
    (await nextRequest(controller, URL)).flush(
      { title: 'x', status: 500 },
      { status: 500, statusText: 'x' },
    );
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('Could not load these limits');
    expect(el.querySelector('input')).toBeNull();
    const save = [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Save')!;
    expect(save.disabled).toBe(true);
  });
});
