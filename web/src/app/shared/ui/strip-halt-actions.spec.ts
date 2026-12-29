import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type WritableSignal, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { HaltView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { StripHaltActions } from './strip-halt-actions';

const KILL = {
  id: 5,
  kind: 'kill',
  scope: 'portfolio',
  portfolio_id: 'pf_paper',
  user_id: 'usr_1',
  halt: 'all',
  reason: 'Pause',
  tripped_by: 'usr_1',
  tripped_at: '2026-10-09T14:00:00Z',
  active: true,
  // Real money: a paper resume asks no code and no typed words (PORT3).
  real_money: true,
} as HaltView;

describe('StripHaltActions', () => {
  let http: HttpTestingController;
  let ensure: ReturnType<typeof vi.fn>;
  let refresh: ReturnType<typeof vi.fn>;

  beforeEach(async () => {
    ensure = vi.fn().mockResolvedValue(true);
    refresh = vi.fn().mockResolvedValue(undefined);
    const halts = signal<HaltView[]>([KILL]);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: StepUpService, useValue: { ensure } },
        {
          provide: HaltStateService,
          useValue: {
            kills: halts,
            active: halts,
            covering: halts,
            scopeText: signal(() => 'Paper portfolio'),
            refresh,
          },
        },
        { provide: PortfolioContextService, useValue: { options: signal([]) } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(TRADER);
    await loading;
  });

  afterEach(() => http.verify());

  async function settle(fixture: { detectChanges(): void }): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  function typeCode(el: HTMLElement, fixture: { detectChanges(): void }, code: string): void {
    const input = el.querySelector<HTMLInputElement>('app-resume-sheet #resume-code')!;
    input.value = code;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  async function openResume() {
    const fixture = TestBed.createComponent(StripHaltActions);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Resume')!.click();
    await settle(fixture);
    (await nextRequest(http, '/api/halts/5/resume-checks')).flush({
      halt_id: 5,
      passed: true,
      checks: [],
    });
    await settle(fixture);
    // A live ticket: the reason and the typed words come before the code.
    for (const [sel, text] of [
      ['#resume-reason', 'Broker back'],
      ['#resume-typed', 'RESUME TRADING'],
    ]) {
      const input = el.querySelector<HTMLInputElement>(`app-resume-sheet ${sel}`)!;
      input.value = text;
      input.dispatchEvent(new Event('input'));
      fixture.detectChanges();
    }
    return { fixture, el };
  }

  it('asks for the stale code on the ticket, sends it at the sixth digit, then one request (F138)', async () => {
    const { fixture, el } = await openResume();
    const ticket = el.querySelector('app-resume-sheet .ticket')!;
    // The code step sits inside the ticket, not in a second dialog.
    expect(ticket.querySelector('#resume-code')).not.toBeNull();
    const submit = el.querySelector<HTMLButtonElement>('app-resume-sheet button[type="submit"]')!;
    expect(submit.disabled).toBe(true);
    typeCode(el, fixture, '123456');

    const verify = await nextRequest(http, '/api/auth/mfa/verify', 'POST');
    expect(verify.request.body).toEqual({ code: '123456' });
    verify.flush({});
    await settle(fixture);

    const post = await nextRequest(http, '/api/halts/5/resume', 'POST');
    expect(ensure).toHaveBeenCalledWith('Resume trading');
    expect(post.request.body).toEqual({ confirmation: 'RESUME TRADING', reason: 'Broker back' });
    post.flush({ ...KILL, active: false });
    await settle(fixture);
    http.expectNone('/api/halts/5/resume');
    expect(refresh).toHaveBeenCalled();
    // Names what started again, for whom (REQ-UX-SAFE-11).
    expect(
      TestBed.inject(ToastService)
        .toasts()
        .map((x) => x.message),
    ).toContain('Trading resumed. Paper portfolio: orders go out again from the next trading run.');
  });

  it('keeps the ticket open with the error when the code is wrong', async () => {
    const { fixture, el } = await openResume();
    typeCode(el, fixture, '000000');
    (await nextRequest(http, '/api/auth/mfa/verify', 'POST')).flush(
      { title: 'Wrong code', detail: 'That code is not valid.', status: 400 },
      { status: 400, statusText: 'Bad Request' },
    );
    await settle(fixture);
    expect(el.querySelector('app-resume-sheet #resume-code-error')).not.toBeNull();
    expect(el.querySelector('app-resume-sheet .ticket')).not.toBeNull();
    http.expectNone('/api/halts/5/resume');
  });

  it('sends nothing when the code is cancelled', async () => {
    ensure.mockResolvedValue(false);
    const { fixture, el } = await openResume();
    typeCode(el, fixture, '123456');
    (await nextRequest(http, '/api/auth/mfa/verify', 'POST')).flush({});
    await settle(fixture);
    expect(ensure).toHaveBeenCalled();
    http.expectNone('/api/halts/5/resume');
  });
});

describe('StripHaltActions clearing a breaker', () => {
  let http: HttpTestingController;
  let halts: WritableSignal<HaltView[]>;

  const BREAKER = {
    ...KILL,
    id: 9,
    kind: 'drawdown',
    portfolio_id: 'pf_live',
    reason: 'Down 8% from the high',
  } as HaltView;

  beforeEach(async () => {
    halts = signal<HaltView[]>([BREAKER]);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: HaltStateService,
          useValue: {
            kills: signal([]),
            active: halts,
            covering: halts,
            scopeText: signal(() => 'Live portfolio'),
            refresh: vi.fn().mockResolvedValue(undefined),
          },
        },
        {
          provide: PortfolioContextService,
          useValue: { options: signal([{ id: 'pf_live', trading: 'live' }]) },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(TRADER);
    await loading;
  });

  afterEach(() => http.verify());

  async function openTicket(halt: Partial<HaltView>): Promise<Element> {
    halts.set([{ ...BREAKER, ...halt }]);
    const fixture = TestBed.createComponent(StripHaltActions);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    el.querySelector<HTMLButtonElement>('button.clear')!.click();
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    return el.querySelector('app-resume-sheet .ticket')!;
  }

  it('shows the LIVE ticket when nothing says the portfolio is on paper', async () => {
    const ticket = await openTicket({ portfolio_id: 'pf_unknown', real_money: undefined });
    expect(ticket.classList).toContain('live');
  });

  it("takes the server's word that a portfolio outside the list is on paper", async () => {
    const ticket = await openTicket({ portfolio_id: 'pf_unknown', real_money: false });
    expect(ticket.classList).not.toContain('live');
  });

  it('clears a live breaker on the LIVE ticket with the brass button, never red (F8)', async () => {
    const fixture = TestBed.createComponent(StripHaltActions);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    el.querySelector<HTMLButtonElement>('button.clear')!.click();
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();

    const ticket = el.querySelector('app-resume-sheet .ticket')!;
    expect(ticket.classList).toContain('live');
    expect(ticket.querySelector('app-mode-stamp')!.textContent).toContain('LIVE');
    expect(ticket.textContent).toContain('Down 8% from the high');
    // No typed words for a clear; real money asks a fresh code on the ticket (PORT4).
    expect(el.querySelector('#resume-code')).not.toBeNull();
    expect(el.querySelector('#resume-typed')).toBeNull();
    const submit = el.querySelector<HTMLButtonElement>('app-resume-sheet button[type="submit"]')!;
    expect(submit.textContent).toContain('Clear halt');
    expect(submit.classList).toContain('btn-live');
    expect(submit.classList).not.toContain('btn-danger');

    const reason = el.querySelector<HTMLTextAreaElement>('#resume-reason')!;
    reason.value = 'Checked the account';
    reason.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(submit.disabled).toBe(true);
    const code = el.querySelector<HTMLInputElement>('#resume-code')!;
    code.value = '123456';
    code.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    (await nextRequest(http, '/api/auth/mfa/verify', 'POST')).flush({});
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    const post = await nextRequest(http, '/api/halts/9/clear', 'POST');
    expect(post.request.body).toEqual({ reason: 'Checked the account' });
    post.flush({ ...BREAKER, active: false });
    await tick();
  });
});
