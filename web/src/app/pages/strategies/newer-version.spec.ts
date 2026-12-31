import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { SubscriptionView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { sub } from '../../../testing/home-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { newerVersion } from '../../../testing/version-fixtures';
import { NewerVersion } from './newer-version';

describe('NewerVersion (REQ-LEAD-LIB-7)', () => {
  let fixture: ComponentFixture<NewerVersion>;
  let controller: HttpTestingController;
  let allowed: boolean;
  let moved: number;

  beforeEach(() => {
    allowed = true;
    moved = 0;
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    vi.spyOn(TestBed.inject(SessionService), 'can').mockImplementation(() => allowed);
  });

  afterEach(() => controller.verify());

  function render(...follows: SubscriptionView[]): HTMLElement {
    fixture = TestBed.createComponent(NewerVersion);
    fixture.componentRef.setInput('follows', follows);
    fixture.componentRef.setInput('strategyName', 'Momentum');
    fixture.componentRef.setInput('portfolioName', (id: string) => `Book ${id}`);
    fixture.componentInstance.moved.subscribe(() => moved++);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  const button = (el: HTMLElement) => el.querySelector('button')!;

  it('shows nothing without a newer version', () => {
    expect(render(sub()).textContent!.trim()).toBe('');
  });

  it('says what changed and links to the newer one', () => {
    const el = render(sub({ newer_version: newerVersion({ n_changes: 3 }) }));
    expect(el.querySelector('a')!.getAttribute('href')).toBe('/strategies/mom_2');
    expect([...el.querySelectorAll('li')].map((l) => l.textContent!.trim())).toEqual([
      '“lookback” went from 90 to 120.',
    ]);
    expect(el.textContent).toContain('More changes not listed here: 2.');
  });

  it('says so when the rules are the same or cannot be read', () => {
    expect(
      render(sub({ newer_version: newerVersion({ changes: [], n_changes: 0 }) })).textContent,
    ).toContain('Both versions have the same rules.');
    expect(
      render(sub({ newer_version: newerVersion({ changes: null, n_changes: 0 }) })).textContent,
    ).toContain('What changed could not be read.');
  });

  it('moves only after a yes, to the version it showed', async () => {
    const confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(false);
    const el = render(sub({ newer_version: newerVersion() }));
    button(el).click();
    await tick();
    expect(confirm.mock.calls[0][0].title).toBe('Move to Momentum two?');
    expect(confirm.mock.calls[0][0].points).toEqual([
      'Its paper days start at 0. The days of the old one do not count for it.',
      'It keeps the same portfolio, weight and limits.',
    ]);
    controller.expectNone((r) => r.method === 'POST');

    confirm.mockResolvedValue(true);
    button(el).click();
    const req = await nextRequest(controller, '/api/subscriptions/sub_1/move', 'POST');
    expect(await new Response(req.request.body as BodyInit).json()).toEqual({ to: 'mom_2' });
    req.flush({ now: sub({ id: 'sub_2', strategy_id: 'mom_2' }), left: sub({ enabled: false }) });
    await tick();
    expect(moved).toBe(1);
  });

  it('reads the follows again when the move is refused', async () => {
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    const el = render(sub({ newer_version: newerVersion() }));
    button(el).click();
    (await nextRequest(controller, '/api/subscriptions/sub_1/move', 'POST')).flush(
      { title: 'Conflict', status: 409, detail: 'there is a newer one' },
      { status: 409, statusText: 'Conflict' },
    );
    await tick();
    expect(moved).toBe(1);
  });

  it('keeps a real-money follow and starts the newer one on Paper', () => {
    const el = render(sub({ mode: 'auto', newer_version: newerVersion({ move: 'beside' }) }));
    expect(el.textContent).toContain('This follow stays as it is.');
    expect(button(el).textContent!.trim()).toBe('Start it on Paper');
  });

  it('has no button when nothing is left to do', () => {
    const el = render(sub({ mode: 'auto', newer_version: newerVersion({ move: 'none' }) }));
    expect(el.querySelector('button')).toBeNull();
  });

  it('names the portfolio when there are several follows', () => {
    const el = render(
      sub({ id: 'a', portfolio_id: 'p1', newer_version: newerVersion() }),
      sub({ id: 'b', portfolio_id: null, mode: 'notify', newer_version: newerVersion() }),
    );
    const names = [...el.querySelectorAll('.move strong')].map((s) => s.textContent!.trim());
    expect(names).toEqual(['In Book p1:', 'No portfolio:']);
  });

  it('is off for a person who may not change follows', () => {
    allowed = false;
    expect(button(render(sub({ newer_version: newerVersion() }))).disabled).toBe(true);
  });
});
