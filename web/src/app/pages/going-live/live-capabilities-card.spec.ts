import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { BrokerCapabilitiesView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { LiveCapabilitiesCard, missingCount } from './live-capabilities-card';

const CAPS: BrokerCapabilitiesView = {
  portfolio_id: 'pf_live',
  has_broker: true,
  read_error: null,
  capabilities: [
    {
      name: 'account',
      label: 'Account balances',
      needed_for: 'The account rules check cash and buying power before each order.',
      when_missing: 'Opening orders are refused. Closes still go out.',
      available: true,
      status: 'available',
    },
    {
      name: 'what_if',
      label: 'What-if margin preview',
      needed_for: 'A margin account asks the broker what each opening order does to its margin.',
      when_missing: 'Opening orders are refused. Closes still go out.',
      available: false,
      status: 'not available at this broker',
    },
  ],
};

describe('missingCount', () => {
  it('counts what the broker lacks', () => {
    expect(missingCount(CAPS)).toBe(1);
    expect(missingCount({ capabilities: [] })).toBe(0);
  });
});

describe('LiveCapabilitiesCard', () => {
  let fixture: ComponentFixture<LiveCapabilitiesCard>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(view: BrokerCapabilitiesView): Promise<HTMLElement> {
    fixture = TestBed.createComponent(LiveCapabilitiesCard);
    fixture.componentRef.setInput('portfolioId', 'pf_live');
    fixture.detectChanges();
    (await nextRequest(http, '/api/portfolios/pf_live/live/capabilities')).flush(view);
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('says "Not available at this broker" and what happens to opens', async () => {
    const el = await render(CAPS);
    const missing = el.querySelector('[data-testid="capability-what_if"]')!;
    expect(missing.getAttribute('data-available')).toBe('false');
    expect(missing.textContent).toContain('Not available at this broker');
    expect(missing.textContent).toContain('Opening orders are refused');
    const there = el.querySelector('[data-testid="capability-account"]')!;
    expect(there.textContent).toContain('Available');
    expect(there.textContent).not.toContain('Opening orders are refused');
    expect(el.textContent).toContain('1 not available');
  });

  it('says a paper portfolio needs no broker', async () => {
    const el = await render({ ...CAPS, has_broker: false, capabilities: [] });
    expect(el.querySelector('[data-testid="capabilities-no-broker"]')?.textContent).toContain(
      'Paper trading needs none',
    );
  });

  it('says why the broker could not be opened', async () => {
    const el = await render({ ...CAPS, read_error: 'gateway down', capabilities: [] });
    expect(el.querySelector('[data-testid="capabilities-read-error"]')?.textContent).toContain(
      'gateway down',
    );
  });
});
