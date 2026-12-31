import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { StrategyStopView, SubscriptionView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { serverSaysMoved } from '../../../testing/console-events';
import { nextRequest, page, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { StrategyStopsPanel, stoppableStrategies } from './strategy-stops-panel';

function follow(over: Partial<SubscriptionView>): SubscriptionView {
  return {
    id: 'sub_1',
    strategy_id: 'momentum',
    strategy_name: 'Momentum',
    strategy_status: 'active',
    portfolio_id: 'pf_paper',
    mode: 'paper',
    enabled: true,
    ...over,
  } as SubscriptionView;
}

const STOP = {
  id: 4,
  portfolio_id: 'pf_live',
  strategy_id: 'momentum',
  user_id: 'usr_t',
  reason: 'Odd fills',
  stopped_by: 'usr_t',
  stopped_at: '2026-12-06T09:00:00Z',
  cleared_at: null,
  cleared_by: null,
  clear_reason: null,
  active: true,
  real_money: true,
} as StrategyStopView;

describe('stoppableStrategies', () => {
  it('keeps enabled follows that place orders, one row per strategy', () => {
    const rows = stoppableStrategies([
      follow({}),
      follow({ id: 's2', portfolio_id: 'pf_live' }),
      follow({ id: 's3', strategy_id: 'alerts', strategy_name: 'Alerts', mode: 'notify' }),
      follow({ id: 's4', strategy_id: 'off', strategy_name: 'Off', enabled: false }),
    ]);
    expect(rows).toEqual([
      { id: 'momentum', name: 'Momentum', portfolios: ['pf_paper', 'pf_live'] },
    ]);
  });
});

describe('StrategyStopsPanel', () => {
  let fixture: ComponentFixture<StrategyStopsPanel>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.fn>;
  let confirmWithReason: ReturnType<typeof vi.fn>;
  let ensure: ReturnType<typeof vi.fn>;

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  /** The panel with both reads still on their way. */
  async function open(): Promise<void> {
    confirm = vi.fn().mockResolvedValue(true);
    confirmWithReason = vi.fn().mockResolvedValue('Fills look fine');
    ensure = vi.fn().mockResolvedValue(true);
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ConfirmService, useValue: { confirm, confirmWithReason } },
        { provide: StepUpService, useValue: { ensure } },
        {
          provide: PortfolioContextService,
          useValue: {
            options: signal([
              book({ id: 'pf_paper', name: 'Paper book' }),
              book({ id: 'pf_live', name: 'Live book', trading: 'live' }),
            ]),
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const signingIn = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(TRADER);
    await signingIn;
    fixture = TestBed.createComponent(StrategyStopsPanel);
    el = fixture.nativeElement;
    fixture.detectChanges();
  }

  async function answerStops(stops: StrategyStopView[] = [STOP]): Promise<void> {
    (await nextRequest(http, '/api/halts/strategy-stops')).flush(page(stops));
    await settle();
  }

  async function answerFollows(): Promise<void> {
    (await nextRequest(http, '/api/subscriptions')).flush(
      page([follow({}), follow({ id: 's2', portfolio_id: 'pf_live' })]),
    );
    await settle();
  }

  async function fail(path: string): Promise<void> {
    (await nextRequest(http, path)).flush(
      { title: 'x', status: 503, detail: 'The database is busy.' },
      { status: 503, statusText: 'Unavailable' },
    );
    await settle();
  }

  async function render(): Promise<void> {
    await open();
    await answerStops();
    await answerFollows();
  }

  function retry(): void {
    el.querySelector<HTMLButtonElement>('app-error-state button')!.click();
    fixture.detectChanges();
  }

  afterEach(() => http.verify());

  it('says the stopped strategies could not load, with a retry, never that there are none', async () => {
    await open();
    await answerFollows();
    await fail('/api/halts/strategy-stops');
    expect(el.querySelector('app-error-state')!.textContent).toContain(
      'Could not load the stopped strategies',
    );
    expect(el.textContent).not.toContain('No strategy is stopped.');
    // A strategy can still be stopped while the list is out.
    expect(el.querySelector('#stop-strategy')).not.toBeNull();
    retry();
    await answerStops();
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(el.querySelector('[aria-label="Stopped strategies"]')!.textContent).toContain(
      'Momentum',
    );
  });

  it('says no strategy is stopped only once the list has answered', async () => {
    await open();
    await answerFollows();
    expect(el.textContent).toContain('Loading the stopped strategies');
    expect(el.textContent).not.toContain('No strategy is stopped.');
    await answerStops([]);
    expect(el.textContent).not.toContain('Loading the stopped strategies');
    expect(el.textContent).toContain('No strategy is stopped.');
  });

  it('never says you follow nothing when that read failed', async () => {
    await open();
    await answerStops([]);
    expect(el.textContent).not.toContain('You follow no strategy that places orders.');
    await fail('/api/subscriptions');
    expect(el.textContent).not.toContain('You follow no strategy that places orders.');
    expect(el.querySelector('app-error-state')!.textContent).toContain(
      'Could not load the strategies you follow',
    );
    retry();
    (await nextRequest(http, '/api/subscriptions')).flush(page([]));
    await settle();
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(el.textContent).toContain('You follow no strategy that places orders.');
  });

  it('keeps Resume on a stopped strategy when the follows could not load', async () => {
    await open();
    await answerStops();
    await fail('/api/subscriptions');
    const list = el.querySelector('[aria-label="Stopped strategies"]')!;
    expect(list.querySelector('button')!.textContent).toContain('Resume');
  });

  it('lists a stop by names, never ids, with the LIVE stamp', async () => {
    await render();
    const list = el.querySelector('[aria-label="Stopped strategies"]')!;
    expect(list.textContent).toContain('Momentum');
    expect(list.textContent).toContain('Live book');
    expect(list.textContent).not.toContain('pf_live');
    expect(list.querySelector('app-mode-stamp')?.textContent).toContain('LIVE');
  });

  it('stops a strategy in one portfolio after a reason and a confirm (PORT5)', async () => {
    await render();
    const where = el.querySelector<HTMLSelectElement>('#stop-where')!;
    where.value = 'pf_paper';
    where.dispatchEvent(new Event('change'));
    const reason = el.querySelector<HTMLInputElement>('#stop-reason')!;
    reason.value = 'Odd fills';
    reason.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    el.querySelector<HTMLFormElement>('.stop-form')!.dispatchEvent(new Event('submit'));
    const post = await nextRequest(http, '/api/halts/strategy-stops', 'POST');
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ tone: 'danger' }));
    expect(post.request.body).toEqual({
      strategy_id: 'momentum',
      reason: 'Odd fills',
      portfolio_id: 'pf_paper',
    });
    post.flush([]);
    (await nextRequest(http, '/api/halts/strategy-stops')).flush(page([STOP]));
    await settle();
  });

  it('sends nothing without a reason', async () => {
    await render();
    el.querySelector<HTMLFormElement>('.stop-form')!.dispatchEvent(new Event('submit'));
    await settle();
    expect(confirm).not.toHaveBeenCalled();
    expect(el.querySelector('#stop-reason')?.getAttribute('aria-invalid')).toBe('true');
    const reason = el.querySelector<HTMLInputElement>('#stop-reason')!;
    expect(reason.getAttribute('aria-describedby')).toBe('stop-reason-error');
    expect(el.querySelector('#stop-reason-error')?.textContent).toContain('Write the reason');
  });

  it('resumes a real-money stop only after a fresh code', async () => {
    await render();
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Resume')!.click();
    const post = await nextRequest(http, '/api/halts/strategy-stops/4/resume', 'POST');
    expect(ensure).toHaveBeenCalled();
    expect(post.request.body).toEqual({ reason: 'Fills look fine' });
    post.flush({ ...STOP, active: false });
    (await nextRequest(http, '/api/halts/strategy-stops')).flush(page([]));
    await settle();
  });

  it('a stop made elsewhere shows within seconds (REQ-QUAL-LIFT-5)', async () => {
    await render();
    serverSaysMoved('halts');
    await settle();
    (await nextRequest(http, '/api/halts/strategy-stops')).flush(page([]));
    await settle();
    expect(el.querySelector('[aria-label="Stopped strategies"]')).toBeNull();
  });

  it('keeps the picked strategy when the follows are read again', async () => {
    await render();
    const reversal = follow({ id: 's3', strategy_id: 'reversal', strategy_name: 'Reversal' });
    const again = async (items: SubscriptionView[]) => {
      serverSaysMoved('follows');
      await settle();
      (await nextRequest(http, '/api/subscriptions')).flush(page(items));
      await settle();
    };
    await again([follow({}), reversal]);
    const pick = () => el.querySelector<HTMLSelectElement>('#stop-strategy')!;
    pick().value = 'reversal';
    pick().dispatchEvent(new Event('change'));
    await settle();

    const where = () => el.querySelector<HTMLSelectElement>('#stop-where')!;
    where().value = 'pf_paper';
    where().dispatchEvent(new Event('change'));
    await settle();

    // Never the first one again under a person about to stop another.
    await again([follow({}), reversal, follow({ id: 's5', strategy_id: 'alpha' })]);
    expect([pick().value, where().value]).toEqual(['reversal', 'pf_paper']);
    // It moved to another portfolio: the old one is no choice any more.
    await again([follow({}), { ...reversal, portfolio_id: 'pf_live' }]);
    expect([pick().value, where().value]).toEqual(['reversal', '']);
    // Its follow is gone: the list starts at the top.
    await again([follow({})]);
    expect(pick().value).toBe('momentum');
  });
});
