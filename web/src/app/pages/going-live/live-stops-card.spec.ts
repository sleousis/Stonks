import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { LiveStopsView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, tick } from '../../../testing/http';
import { ETORO_STOP_NOTE } from '../../../testing/portfolio-fixtures';
import { LiveStopsCard } from './live-stops-card';

const OFF: LiveStopsView = {
  portfolio_id: 'pf_live',
  mode: 'paper',
  live: false,
  real_money: false,
  stops_on: false,
  broker: 'Interactive Brokers',
  broker_holds_stops: true,
  stop_note: null,
  stops_required: false,
  accepted_at: null,
  accept_statement: 'My positions have no stop.',
  accept_phrase: 'I ACCEPT NO STOPS',
  unprotected: [],
};
/** A broker that cannot hold a stop (REQ-EXEC-DOWN-10). */
const ETORO: LiveStopsView = {
  ...OFF,
  broker: 'eToro',
  broker_holds_stops: false,
  stop_note: ETORO_STOP_NOTE,
};
const URL = '/api/portfolios/pf_live/live/stops';

/** REQ-EXEC-DOWN-2: stops on, or the risk accepted in writing, never by itself. */
describe('LiveStopsCard', () => {
  let fixture: ComponentFixture<LiveStopsCard>;
  let http: HttpTestingController;
  let allowed: boolean;

  beforeEach(() => {
    allowed = true;
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockImplementation(() => allowed);
    vi.spyOn(session, 'whyNot').mockImplementation(() => (allowed ? null : 'Traders only.'));
    vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(true);
  });

  afterEach(() => http.verify());

  async function render(view: LiveStopsView = OFF): Promise<HTMLElement> {
    fixture = TestBed.createComponent(LiveStopsCard);
    fixture.componentRef.setInput('portfolioId', 'pf_live');
    fixture.detectChanges();
    (await nextRequest(http, URL)).flush(view);
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function button(el: HTMLElement, text: string) {
    return [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
  }

  it('turns stops on for this portfolio', async () => {
    const el = await render();
    expect(el.textContent).toContain('Off, not decided');
    const changed = vi.fn();
    fixture.componentInstance.changed.subscribe(changed);
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    button(el, 'Turn stops on')!.click();
    const req = await nextRequest(http, URL, 'PUT');
    expect(req.request.method).toBe('PUT');
    expect(req.request.body).toEqual({ choice: 'stops_on' });
    req.flush({ ...OFF, stops_on: true });
    await tick();
    fixture.detectChanges();
    expect(changed).toHaveBeenCalled();
    expect(button(el, 'Turn stops on')).toBeUndefined();
  });

  it('accepts the risk only with the typed words', async () => {
    const el = await render();
    const confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    button(el, 'Trade without stops')!.click();
    const req = await nextRequest(http, URL, 'PUT');
    expect(confirm.mock.calls[0][0]).toMatchObject({
      message: 'My positions have no stop.',
      typedConfirmation: 'I ACCEPT NO STOPS',
    });
    expect(req.request.body).toEqual({ choice: 'accept_risk', confirm: 'I ACCEPT NO STOPS' });
    req.flush({ ...OFF, accepted_at: '2026-12-14T10:00:00Z' });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('[data-testid="stops-accepted"]')).not.toBeNull();
    expect(el.textContent).toContain('Off, risk accepted');
  });

  it('sends nothing when the person cancels', async () => {
    const el = await render();
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(false);
    button(el, 'Trade without stops')!.click();
    await tick();
    expect(el.textContent).toContain('Off, not decided');
  });

  it('offers no choice where the limits turn stops on everywhere', async () => {
    const el = await render({ ...OFF, stops_on: true, stops_required: true });
    expect(el.querySelector('[data-testid="stops-required"]')).not.toBeNull();
    expect(button(el, 'Trade without stops')).toBeUndefined();
  });

  it('names a broker that cannot hold a stop and offers only the written word', async () => {
    const el = await render(ETORO);
    const note = el.querySelector('[data-testid="stops-not-held"]')?.textContent;
    expect(note).toContain('Stonks cannot place a protective stop at eToro');
    expect(note).toContain('accept in writing that you have none');
    expect(button(el, 'Turn stops on')).toBeUndefined();
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    button(el, 'Trade without stops')!.click();
    const req = await nextRequest(http, URL, 'PUT');
    expect(req.request.body).toEqual({ choice: 'accept_risk', confirm: 'I ACCEPT NO STOPS' });
    req.flush({ ...ETORO, accepted_at: '2026-12-14T10:00:00Z' });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Off, risk accepted');
    expect(el.querySelector('[data-testid="stops-accepted"]')).not.toBeNull();
    expect(el.querySelector('[data-testid="stops-not-held"]')).not.toBeNull();
    expect(button(el, 'Trade without stops')).toBeUndefined();
  });

  it('never reads stops as on where the broker cannot hold them', async () => {
    const el = await render({ ...ETORO, stops_on: true, stops_required: true });
    expect(el.textContent).toContain('Off, not decided');
    expect(el.querySelector('[data-testid="stops-required"]')).toBeNull();
    expect(button(el, 'Trade without stops')).toBeDefined();
  });

  it('is read only without the permission', async () => {
    allowed = false;
    const el = await render();
    expect(button(el, 'Turn stops on')!.disabled).toBe(true);
  });
});
