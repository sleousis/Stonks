import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type {
  GateDayView,
  GateReportView,
  LiveStageView,
  PromotionPreviewView,
} from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import {
  CHECK_STATE_PILL,
  CHECK_STATE_WORDS,
  checkLabel,
  checkState,
  dirtyReasons,
  lowerStages,
  stageWords,
} from '../../shared/live-stages';
import { RISK_POINTS } from '../../shared/risk-notice';
import { nextRequest, tick } from '../../../testing/http';
import { LiveStageCard, gateFigures, keptChecks } from './live-stage-card';

const DAY: GateDayView = {
  session_date: '2026-09-25',
  stage: 'broker_paper',
  orders_sent: 4,
  orders_filled: 3,
  orders_rejected: 1,
  orders_refused: 0,
  stuck_orders: 1,
  fills: 3,
  fills_missing_commission: 0,
  tca_orders: 3,
  tca_gap_bps: 2.5,
  live_return: 0.01,
  model_return: 0.008,
  drift_items: 0,
  reject_rate: 0.25,
  clean: false,
};

const STAGE: LiveStageView = {
  portfolio_id: 'pf_live',
  stage: 'broker_paper',
  path: ['sim_paper', 'gateway_readonly', 'broker_paper', 'live_small', 'live_scale'],
  next_stage: 'live_small',
  real_money: false,
  history: [
    {
      id: 1,
      from_stage: 'sim_paper',
      to_stage: 'broker_paper',
      direction: 'promote',
      actor: 'user:u1',
      reason: 'soak starts',
      gate_report: { passed: true },
      created_at: '2026-08-03T12:00:00Z',
    },
  ],
  days: [{ ...DAY, session_date: '2026-09-24', clean: true, stuck_orders: 0, reject_rate: 0 }, DAY],
};

function report(passed: boolean): GateReportView {
  return {
    portfolio_id: 'pf_live',
    from_stage: 'broker_paper',
    target: 'live_small',
    passed,
    checks: [
      { name: 'sessions', passed: true, detail: '20 sessions recorded', value: 20, required: 20 },
      { name: 'clean_sessions', passed, detail: 'clean for the last 20 sessions' },
      { name: 'kill_switch_drill', passed: null, detail: 'unavailable: drills come later' },
    ],
    metrics: { sessions: 20, clean_streak: 20, reject_rate: 0.01, tca_gap_bps: 1.25 },
    computed_at: '2026-09-27T20:00:00Z',
  };
}

describe('live stage words', () => {
  it('names the stages and what moving down may reach', () => {
    expect(stageWords('live_small')).toMatchObject({ label: 'Real money, small', live: true });
    expect(stageWords('broker_paper').live).toBe(false);
    expect(lowerStages('live_small')).toEqual(['sim_paper', 'gateway_readonly', 'broker_paper']);
    expect(lowerStages('sim_paper')).toEqual([]);
    // REQ-EXEC-STAGE-14: the read-only gateway stage sits before broker paper
    expect(stageWords('gateway_readonly')).toMatchObject({
      label: 'Broker read-only',
      live: false,
    });
  });

  it('reads a check as met, not met or no data yet', () => {
    expect([true, false, null].map((passed) => checkState({ passed }))).toEqual([
      'pass',
      'fail',
      'none',
    ]);
  });

  it('reads a check that only advises as a warning, never as missing data', () => {
    // a broker with no pre-open quotes will never have them (REQ-EXEC-TKT-7)
    const quotes = { name: 'preopen_quotes', passed: null };
    expect(checkState(quotes)).toBe('warn');
    expect(CHECK_STATE_WORDS.warn).toBe('Warning');
    expect(CHECK_STATE_PILL.warn.tone).toBe('warn');
    expect(checkState({ name: 'uptime', passed: null })).toBe('none');
    expect(checkLabel('preopen_quotes')).toBe('Pre-open prices from the broker');
  });

  it('names every gate check in plain words, the replay check too', () => {
    expect(checkLabel('recent_replay')).toBe('Recent sessions replay cleanly');
    expect(checkLabel('kill_switch_drill')).toBe('Stop trading tested');
    expect(checkLabel('read_only_kept')).toBe('No order sent while read-only');
    expect(checkLabel('opening_auction')).toBe('Orders went in at the opening auction');
  });

  it('reads the checks a stage change kept, and nothing from a demotion', () => {
    expect(
      keptChecks({ checks: [{ name: 'sessions', passed: true, detail: '20 sessions' }] }),
    ).toEqual([{ name: 'sessions', passed: true, detail: '20 sessions' }]);
    expect(keptChecks(null)).toEqual([]);
    expect(keptChecks({ passed: true })).toEqual([]);
    expect(checkLabel('uptime')).toBe('Broker link up in submit windows');
  });

  it('says why a session was not clean', () => {
    expect(dirtyReasons(DAY)).toEqual(['1 order still open', '25% rejected']);
  });

  it('shows the gate figures, with none yet for missing ones', () => {
    const figures = gateFigures(report(true));
    expect(figures.find((f) => f.label === 'Cost gap')?.value).toBe('1.3 bps');
    expect(figures.find((f) => f.label === 'Tracking error')?.value).toBe('None yet');
    expect(figures.find((f) => f.label === 'Broker link up')?.value).toBe('None yet');
  });
});

describe('LiveStageCard', () => {
  let fixture: ComponentFixture<LiveStageCard>;
  let http: HttpTestingController;
  let allowed: boolean;
  let confirm: ReturnType<typeof vi.spyOn>;
  let ensure: ReturnType<typeof vi.spyOn>;
  let stageMoved: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    allowed = true;
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockImplementation(() => allowed);
    vi.spyOn(session, 'whyNot').mockImplementation(() => (allowed ? null : 'Traders only.'));
    confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    ensure = vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(true);
    stageMoved = vi
      .spyOn(TestBed.inject(PortfolioContextService), 'stageMoved')
      .mockResolvedValue(undefined);
  });

  afterEach(() => http.verify());

  async function render(passed = true, stage: LiveStageView = STAGE): Promise<HTMLElement> {
    fixture = TestBed.createComponent(LiveStageCard);
    fixture.componentRef.setInput('portfolioId', 'pf_live');
    fixture.componentRef.setInput('portfolioName', 'Main live');
    fixture.detectChanges();
    (await nextRequest(http, '/api/portfolios/pf_live/live/stage')).flush(stage);
    (await nextRequest(http, '/api/portfolios/pf_live/live/gate-report')).flush(report(passed));
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function type(el: HTMLElement, selector: string, value: string) {
    const input = el.querySelector<HTMLTextAreaElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  function button(el: HTMLElement, text: string) {
    return [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!;
  }

  it('shows the ladder with the current stage marked, and the checks', async () => {
    const el = await render();
    const here = el.querySelector('.step[aria-current="step"]');
    expect(here?.textContent).toContain('Broker paper');
    expect(el.querySelectorAll('.step.done').length).toBe(2);
    expect(el.textContent).toContain('To move up to Real money, small');
    const checks = [...el.querySelectorAll('.checks li')].map((li) => li.textContent ?? '');
    expect(checks.find((t) => t.includes('Stop trading tested'))).toContain('Not enough data yet');
    expect(el.querySelector('.stage-note')?.textContent).toContain('never moves the stage');
    const days = [...el.querySelectorAll('.days li')].map((li) => li.textContent ?? '');
    expect(days[0]).toContain('Not clean');
    expect(days[0]).toContain('1 order still open');
  });

  const PRACTICE: LiveStageView = {
    ...STAGE,
    stage: 'exchange_practice',
    path: ['sim_paper', 'gateway_readonly', 'exchange_practice', 'live_small', 'live_scale'],
    order_checks: {
      broker: 'Kraken',
      order_types: ['market', 'limit'],
      checks: [
        {
          order_type: 'limit',
          ticker: 'BTC-EUR.CC',
          quantity: 0.0001,
          passed: false,
          detail: 'EOrder:Trading agreement required',
          checked_at: '2026-12-28T10:00:00Z',
        },
      ],
    },
  };

  it('walks Practice in place of Broker paper and asks the exchange about each order type', async () => {
    // REQ-LEAD-COIN-18: Kraken has no paper account
    const el = await render(true, PRACTICE);
    const steps = [...el.querySelectorAll('.step-name')].map((s) => s.textContent);
    expect(steps).toEqual([
      'Simulated',
      'Broker read-only',
      'Practice',
      'Real money, small',
      'Real money, full',
    ]);
    expect(el.querySelector('.step[aria-current="step"]')?.textContent).toContain('Practice');
    const rows = () =>
      [...el.querySelectorAll('[data-testid="order-checks"] li')].map((li) => li.textContent ?? '');
    expect(rows()[0]).toContain('Not asked yet');
    expect(rows()[1]).toContain('Failed');
    expect(rows()[1]).toContain('Trading agreement required');
    button(el, 'Ask the exchange').click();
    const post = await nextRequest(http, '/api/portfolios/pf_live/live/order-checks', 'POST');
    expect(post.request.body).toEqual({});
    const passed = PRACTICE.order_checks!.checks.map((c) => ({ ...c, passed: true, detail: '' }));
    post.flush({ ...PRACTICE, order_checks: { ...PRACTICE.order_checks!, checks: passed } });
    (await nextRequest(http, '/api/portfolios/pf_live/live/gate-report')).flush(report(true));
    await tick();
    fixture.detectChanges();
    expect(rows()[1]).toContain('Passed');
  });

  it('says how many real orders are still held to the smallest size', async () => {
    const live: LiveStageView = { ...PRACTICE, stage: 'live_small', order_checks: null };
    let el = await render(true, { ...live, first_orders_left: 7 });
    expect(el.querySelector('[data-testid="first-orders"]')?.textContent).toContain('7 to go');
    expect(el.querySelector('[data-testid="order-checks"]')).toBeNull();
    el = await render(true, { ...live, first_orders_left: 0 });
    expect(el.querySelector('[data-testid="first-orders"]')).toBeNull();
  });

  it('warns about an algo paper does not run and lists what paper does not model', async () => {
    fixture = TestBed.createComponent(LiveStageCard);
    fixture.componentRef.setInput('portfolioId', 'pf_live');
    fixture.componentRef.setInput('portfolioName', 'Main live');
    fixture.detectChanges();
    (await nextRequest(http, '/api/portfolios/pf_live/live/stage')).flush({
      ...STAGE,
      warnings: ['VWAP is set on this portfolio but was not exercised in paper.'],
      history: [
        {
          ...STAGE.history[0],
          gate_report: {
            passed: true,
            checks: [{ name: 'sessions', passed: true, detail: '5 sessions recorded' }],
          },
        },
      ],
    });
    (await nextRequest(http, '/api/portfolios/pf_live/live/gate-report')).flush({
      ...report(true),
      notes: ['Fills are simulated at the top of book.'],
    });
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('[data-testid="stage-warning"]')!.textContent).toContain('VWAP');
    expect(el.querySelector('[data-testid="paper-notes"]')!.textContent).toContain('top of book');
    // REQ-EXEC-STAGE-13: each promotion keeps the gate report it passed.
    const kept = el.querySelector('[data-testid="kept-report-1"]')!;
    expect(kept.textContent).toContain('Gate report it passed');
    expect(kept.textContent).toContain('Trading days at this stage');
  });

  it('moves up after the ticket, the typed stage name and a fresh code', async () => {
    const el = await render();
    type(el, '#stage-up-reason', 'soak went well');
    fixture.detectChanges();
    button(el, 'Move up to Real money, small').click();
    const post = await nextRequest(http, '/api/portfolios/pf_live/live/stage/promote', 'POST');
    const options = confirm.mock.calls[0][0] as {
      typedConfirmation: string;
      tone: string;
      ticket: { live: boolean; lines: { label: string; value: string; text?: boolean }[] };
      points: string[];
      link: { href: string };
    };
    expect(options.typedConfirmation).toBe('Real money, small');
    // the first step into real money says the risk notice again (ACCT-REG-7)
    expect(options.points).toEqual([...RISK_POINTS]);
    expect(options.link.href).toBe('/legal/risk');
    // the typed reason wraps in the ticket instead of running past it
    expect(options.ticket.lines.find((l) => l.label === 'Reason')).toEqual({
      label: 'Reason',
      value: 'soak went well',
      text: true,
    });
    expect(options.tone).toBe('danger');
    expect(options.ticket.live).toBe(true);
    expect(ensure).toHaveBeenCalledTimes(1);
    expect(post.request.body).toEqual({
      to_stage: 'live_small',
      reason: 'soak went well',
      confirm: 'live_small',
    });
    post.flush({ ...STAGE, stage: 'live_small', next_stage: 'live_scale', real_money: true });
    (await nextRequest(http, '/api/portfolios/pf_live/live/gate-report')).flush({
      ...report(false),
      from_stage: 'live_small',
      target: 'live_scale',
    });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.step[aria-current="step"]')?.textContent).toContain(
      'Real money, small',
    );
    // Every page that stamps PAPER or LIVE from the portfolio list hears of it.
    expect(stageMoved).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ portfolio_id: 'pf_live', stage: 'live_small', real_money: true }),
    );
  });

  it('shows the order preview kept with a move up, or why there is none', async () => {
    const [move] = STAGE.history;
    const kept = {
      available: true,
      reason: null,
      taken_at: '2026-08-03T12:00:00Z',
      preview: {
        status: 'ok',
        reason: null,
        orders: [{ client_id: 'c1', ticker: 'UP.US', side: 'buy', quantity: 2 }],
      },
    } as unknown as PromotionPreviewView;
    const el = await render(true, {
      ...STAGE,
      history: [
        { ...move, id: 3, preview: kept },
        {
          ...move,
          id: 2,
          preview: { ...kept, available: false, reason: 'no live book yet', preview: null },
        },
        { ...move, id: 1, preview: null },
      ],
    });
    const rows = [...el.querySelectorAll('.history > ul > li')];
    expect(rows[0].querySelector('.kept')?.textContent).toContain('1 order would go out.');
    expect(rows[0].querySelector('.kept-orders li')?.textContent).toContain('UP.US');
    expect(rows[1].querySelector('.kept')?.textContent).toContain('no live book yet');
    expect(rows[1].querySelector('.kept-orders')).toBeNull();
    expect(rows[2].querySelector('.kept')).toBeNull();
  });

  it('cannot move up while a check is not met', async () => {
    const el = await render(false);
    expect(button(el, 'Move up to Real money, small').disabled).toBe(true);
    expect(el.textContent).toContain('Every check must be met first.');
  });

  it('needs a reason to move up', async () => {
    const el = await render();
    el.querySelector<HTMLFormElement>('form[aria-labelledby="move-up-title"]')!.dispatchEvent(
      new Event('submit'),
    );
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Say why now.');
    expect(confirm).not.toHaveBeenCalled();
  });

  it('moves down with a reason and no code', async () => {
    const el = await render();
    el.querySelector<HTMLDetailsElement>('.move-down')!.open = true;
    type(el, '#stage-down-reason', 'bad week');
    fixture.detectChanges();
    button(el, 'Move down').click();
    const post = await nextRequest(http, '/api/portfolios/pf_live/live/stage/demote', 'POST');
    expect(post.request.body).toEqual({ to_stage: 'gateway_readonly', reason: 'bad week' });
    expect(ensure).not.toHaveBeenCalled();
    post.flush({ ...STAGE, stage: 'gateway_readonly', next_stage: 'broker_paper' });
    (await nextRequest(http, '/api/portfolios/pf_live/live/gate-report')).flush(report(false));
    await tick();
    expect(stageMoved).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ stage: 'gateway_readonly', real_money: false }),
    );
  });

  it('stamps a move down to a lower real-money stage as real money', async () => {
    confirm.mockResolvedValue(false);
    const el = await render(true, {
      ...STAGE,
      stage: 'live_scale',
      next_stage: null,
      real_money: true,
    });
    el.querySelector<HTMLDetailsElement>('.move-down')!.open = true;
    type(el, '#stage-down-reason', 'smaller for now');
    fixture.detectChanges();
    button(el, 'Move down').click();
    await tick();
    const options = confirm.mock.calls[0][0] as { ticket: { live: boolean }; message: string };
    expect(options.message).toContain('keeps trading real money');
    expect(options.ticket.live).toBe(true);
  });

  it('turns the controls off for someone who may not change the stage', async () => {
    allowed = false;
    const el = await render();
    expect(button(el, 'Move up to Real money, small').disabled).toBe(true);
    expect(button(el, 'Move down').disabled).toBe(true);
  });
});
