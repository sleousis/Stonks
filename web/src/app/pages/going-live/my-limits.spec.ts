import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { RiskPolicy } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { RiskLimitsPanel } from '../../shared/ui/risk-limits-panel';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';

const RISK: RiskPolicy = {
  enabled: true,
  max_weight_per_ticker: 0.25,
  max_open_positions: 10,
  cash_buffer_fraction: 0.05,
  min_order_notional: 100,
  max_weight_per_asset_class: { crypto: 0.1 },
};

function limitsView(mine: Record<string, number>) {
  return { system: RISK, mine, effective: { ...RISK, ...mine }, ignored: [] };
}

/** Your own limits, a section of Going live since F3 (was Settings, Risk limits). */
describe('My limits on Going live', () => {
  let fixture: ComponentFixture<RiskLimitsPanel>;
  let http: HttpTestingController;
  let el: HTMLElement;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush({ ...TRADER, via: 'session' });
    await loading;
    fixture = TestBed.createComponent(RiskLimitsPanel);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, '/api/risk/limits')).flush(limitsView({}));
    await tick();
    fixture.detectChanges();
  });

  afterEach(() => http.verify());

  function type(id: string, value: string): void {
    const input = el.querySelector<HTMLInputElement>(id)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  function save(): void {
    [...el.querySelectorAll('button')]
      .find((b) => b.textContent?.trim() === 'Save limits')!
      .click();
  }

  it('saves your own risk limits, percents as fractions', async () => {
    type('#limit-max_weight_per_ticker', '20');
    type('#limit-max_open_positions', '8');
    type('#limits-reason', 'Smaller bets this month');
    fixture.detectChanges();
    save();
    const req = await nextRequest(http, '/api/risk/limits', 'PUT');
    expect(req.request.body).toEqual({
      limits: { max_weight_per_ticker: 0.2, max_open_positions: 8 },
      reason: 'Smaller bets this month',
    });
    req.flush(limitsView({ max_weight_per_ticker: 0.2, max_open_positions: 8 }));
    await tick();
    fixture.detectChanges();
    expect(el.querySelector<HTMLInputElement>('#limit-max_weight_per_ticker')!.value).toBe('20');
  });

  it('asks why before it saves (REQ-API-WRITE-4)', async () => {
    type('#limit-max_open_positions', '8');
    fixture.detectChanges();
    save();
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.error')!.textContent).toContain('Say why.');
    http.expectNone('/api/risk/limits');
  });

  it('refuses a percent over 100 before sending', async () => {
    document.body.append(el);
    type('#limit-cash_buffer_fraction', '150');
    fixture.detectChanges();
    save();
    await tick();
    expect(document.activeElement?.id).toBe('limit-cash_buffer_fraction');
    el.remove();
    fixture.detectChanges();
    expect(el.textContent).toContain('Cash to keep is a percent, at most 100.');
    http.expectNone('/api/risk/limits');
  });
});
