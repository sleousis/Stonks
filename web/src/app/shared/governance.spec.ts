import { ChangeDetectionStrategy, Component, viewChild } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { BrokerInfo, GoLiveReport, StatusChangeRequest } from '../api/models';
import { ApiError } from '../core/http/api-error';
import type { ToastService } from '../core/notify/toast.service';
import { tick } from '../../testing/http';
import {
  answerDialog,
  dialogForm,
  fillDialog,
  goLiveReport,
  isHoldDialog,
} from '../../testing/status-dialog';
import {
  HELD_POSITIONS_LINE,
  type PromotionSteps,
  brokerName,
  demoteOptions,
  followerBooks,
  haltLine,
  isGoLiveRefusal,
  recordBooks,
  tradesYourRealMoney,
  promoteThroughGate,
  tradesRealMoney,
} from './governance';
import { StatusChangeDialog } from './ui/status-change-dialog';

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusChangeDialog],
  template: `<app-status-change-dialog />`,
})
class Host {
  readonly dialog = viewChild.required(StatusChangeDialog);
}

function refusal(): ApiError {
  return new ApiError(409, 'Conflict', 'Go-live gate failed.');
}

describe('promoteThroughGate', () => {
  let fixture: ComponentFixture<Host>;
  let el: HTMLElement;
  let toasts: { error: ReturnType<typeof vi.fn> };
  let promote: ReturnType<typeof vi.fn<(body: StatusChangeRequest) => Promise<string>>>;
  let golive: ReturnType<typeof vi.fn<() => Promise<GoLiveReport>>>;
  let busy: boolean[];

  beforeEach(async () => {
    fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    el = fixture.nativeElement;
    toasts = { error: vi.fn() };
    promote = vi.fn<(body: StatusChangeRequest) => Promise<string>>();
    golive = vi.fn<() => Promise<GoLiveReport>>().mockResolvedValue(goLiveReport('mom', true));
    busy = [];
  });

  function start(extra: Partial<PromotionSteps<string>> = {}) {
    return promoteThroughGate({
      id: 'mom',
      dialog: fixture.componentInstance.dialog(),
      toasts: toasts as unknown as ToastService,
      golive,
      promote,
      title: 'Go live with mom?',
      message: 'It trades from the next run.',
      confirmLabel: 'Go live',
      busy: (on) => busy.push(on),
      ...extra,
    });
  }

  async function settle(): Promise<void> {
    await tick();
    fixture.detectChanges();
  }

  function cancel(): void {
    const button = [...dialogForm(el)!.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === 'Cancel',
    )!;
    button.click();
  }

  it('gives focus back to the button that opened it, even one switched off meanwhile (REQ-STRAT-UI-11)', async () => {
    const opener = document.createElement('button');
    document.body.append(opener, el);
    const dialog = el.querySelector('dialog')!;
    Object.assign(dialog, {
      showModal: () => dialog.setAttribute('open', ''),
      close: () => dialog.removeAttribute('open'),
    });
    opener.focus();
    const result = start({
      busy: (on) => {
        opener.disabled = on;
        if (on) opener.blur();
      },
    });
    await settle();
    expect(document.activeElement).not.toBe(opener);
    cancel();
    await expect(result).resolves.toBeNull();
    await settle();
    await fixture.whenStable();
    expect(document.activeElement).toBe(opener);
    opener.remove();
  });

  it('shows the go-live verdict and confirms a passing promotion by holding, not typing', async () => {
    promote.mockResolvedValue('done');
    const result = start();
    await settle();

    expect(dialogForm(el)!.textContent).toContain('Approval check passed');
    expect(isHoldDialog(el)).toBe(true);
    expect(dialogForm(el)!.querySelector('input')).toBeNull();

    answerDialog(fixture, { reason: 'Paper period looks solid' });
    await expect(result).resolves.toBe('done');
    expect(promote).toHaveBeenCalledWith({ reason: 'Paper period looks solid', override: false });
    expect(busy).toEqual([true, false, true, false]);
  });

  it('resolves null and never promotes when the first dialog is cancelled', async () => {
    const result = start();
    await settle();
    cancel();
    await expect(result).resolves.toBeNull();
    expect(promote).not.toHaveBeenCalled();
  });

  it('still asks when the go-live report fails to load, with a note', async () => {
    golive.mockRejectedValue(new ApiError(500, 'x', 'boom'));
    promote.mockResolvedValue('done');
    const result = start();
    await settle();
    expect(dialogForm(el)!.textContent).toContain('Could not run the approval check first (boom)');
    answerDialog(fixture, { reason: 'why' });
    await expect(result).resolves.toBe('done');
  });

  it('on a 409 opens the override dialog and retries with override true', async () => {
    promote.mockRejectedValueOnce(refusal()).mockResolvedValueOnce('overridden');
    const result = start();
    await settle();
    answerDialog(fixture, { reason: 'first try' });
    await settle();

    const form = dialogForm(el)!;
    expect(form.textContent).toContain('The approval check refused mom');
    expect(form.textContent).toContain('Go-live gate failed.');
    expect(isHoldDialog(el)).toBe(false);
    expect(form.textContent).toContain('Type override to confirm');

    // Too short for an override.
    expect(fillDialog(fixture, { reason: 'Short reason', typed: 'override' }).disabled).toBe(true);

    answerDialog(fixture, { reason: 'Board approved the early start', typed: 'override' });
    await expect(result).resolves.toBe('overridden');
    expect(promote).toHaveBeenLastCalledWith({
      reason: 'Board approved the early start',
      override: true,
    });
    expect(toasts.error).not.toHaveBeenCalled();
  });

  it('resolves null when the override dialog is cancelled', async () => {
    promote.mockRejectedValueOnce(refusal());
    const result = start();
    await settle();
    answerDialog(fixture, { reason: 'first try' });
    await settle();
    cancel();
    await expect(result).resolves.toBeNull();
    expect(promote).toHaveBeenCalledTimes(1);
  });

  it('toasts other errors and stops', async () => {
    promote.mockRejectedValue(new ApiError(500, 'Server error', 'down'));
    const result = start();
    await settle();
    answerDialog(fixture, { reason: 'go' });
    await expect(result).resolves.toBeNull();
    expect(toasts.error).toHaveBeenCalledWith('down', 'Server error');
    expect(dialogForm(el)).toBeNull();
  });

  it('toasts an error from the override retry', async () => {
    promote
      .mockRejectedValueOnce(refusal())
      .mockRejectedValueOnce(new ApiError(500, 'Oops', 'again'));
    const result = start();
    await settle();
    answerDialog(fixture, { reason: 'first try' });
    await settle();
    answerDialog(fixture, { reason: 'Board approved the early start', typed: 'override' });
    await expect(result).resolves.toBeNull();
    expect(toasts.error).toHaveBeenCalledWith('again', 'Oops');
  });
});

describe('promoteThroughGate ticket (UX-03)', () => {
  let fixture: ComponentFixture<Host>;
  let el: HTMLElement;
  const alpaca = (paper: boolean): BrokerInfo => ({
    kind: 'alpaca',
    paper,
    allow_live: true,
    credentials_configured: true,
    real_money_books: 0,
    trades_real_money: !paper,
  });

  beforeEach(async () => {
    fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    el = fixture.nativeElement;
  });

  async function open(broker: BrokerInfo, extra: Partial<PromotionSteps<string>> = {}) {
    const result = promoteThroughGate({
      id: 'momentum_3fa9c21b',
      name: 'Momentum 3fa9',
      dialog: fixture.componentInstance.dialog(),
      toasts: { error: vi.fn() } as unknown as ToastService,
      golive: () => Promise.resolve(goLiveReport('momentum_3fa9c21b', true)),
      promote: () => Promise.resolve('done'),
      broker: () => Promise.resolve(broker),
      followers: () =>
        Promise.resolve([{ name: 'Main book', mode: 'Paper', live: false, stage: null }]),
      title: 'Go live with Momentum 3fa9?',
      message: 'It places orders from the next trading run.',
      confirmLabel: 'Go live',
      ...extra,
    });
    await tick();
    fixture.detectChanges();
    return { result, form: dialogForm(el)! };
  }

  it('LIVE stamp and ticket lines when broker.paper is false, PAPER otherwise', async () => {
    const live = await open(alpaca(false));
    const ticket = live.form.querySelector('.ticket')!;
    expect(ticket.classList).toContain('live');
    expect(ticket.querySelector('app-mode-stamp')!.textContent).toContain('LIVE');
    expect(ticket.textContent).toContain('Momentum 3fa9');
    expect(ticket.textContent).toContain('Main book');
    expect(ticket.textContent).toContain('Alpaca live account');
    expect(ticket.textContent).toContain('Default follows it, Paper');
    expect(live.form.textContent).toContain('Real money');
    // Real money needs the name typed, not a hold.
    expect(isHoldDialog(el)).toBe(false);

    const paper = await open(alpaca(true));
    const paperTicket = paper.form.querySelector('.ticket')!;
    expect(paperTicket.classList).not.toContain('live');
    expect(paperTicket.querySelector('app-mode-stamp')!.textContent).toContain('PAPER');
    expect(paper.form.textContent).toContain('No real money moves');
    expect(paper.form.textContent).not.toMatch(/real orders/i);
    expect(paper.form.textContent).not.toContain('Real money');
    expect(isHoldDialog(el)).toBe(true);
    await expect(live.result).resolves.toBeNull();
  });

  it('lists each of your portfolios with its own PAPER or LIVE stamp and follow mode (STRAT-GATE-12)', async () => {
    const report = { ...goLiveReport('momentum_3fa9c21b', true), real_money_books: 1 };
    const { form } = await open(alpaca(true), {
      golive: () => Promise.resolve(report),
      followers: () =>
        Promise.resolve([
          { name: 'Main book', mode: 'Paper', live: false, stage: 'sim_paper' },
          { name: 'IBKR real', mode: 'Approve each trade', live: true, stage: 'live_small' },
        ]),
    });
    const rows = [...form.querySelectorAll('.ticket-books li')];
    expect(rows.map((r) => r.querySelector('.book-name')!.textContent)).toEqual([
      'Main book',
      'IBKR real',
    ]);
    expect(rows.map((r) => r.querySelector('.book-mode')!.textContent)).toEqual([
      'Paper',
      'Approve each trade',
    ]);
    expect(rows.map((r) => r.querySelector('.stamp')!.getAttribute('data-mode'))).toEqual([
      'paper',
      'live',
    ]);
    // Each stamp says its money in words for screen readers.
    expect(rows[1].querySelector('.stamp')!.textContent).toContain('real money');
  });

  it("counts other people's portfolios by stamp and mode, without a name (STRAT-GATE-12)", async () => {
    const report = {
      ...goLiveReport('momentum_3fa9c21b', true),
      real_money_books: 1,
      other_follows: [
        { mode: 'auto' as const, live: true, portfolios: 1 },
        { mode: 'paper' as const, live: false, portfolios: 3 },
      ],
    };
    const { form } = await open(alpaca(true), { golive: () => Promise.resolve(report) });
    const rows = [...form.querySelectorAll('.ticket-books li')];
    expect(rows.map((r) => r.querySelector('.book-name')!.textContent)).toEqual([
      'Main book',
      '1 portfolio of someone else',
      '3 portfolios of other people',
    ]);
    expect(rows.map((r) => r.querySelector('.book-mode')!.textContent)).toEqual([
      'Paper',
      'Automatic',
      'Paper',
    ]);
    expect(rows.map((r) => r.querySelector('.stamp')!.getAttribute('data-mode'))).toEqual([
      'paper',
      'live',
      'paper',
    ]);
    expect(form.querySelector('.ticket-books-head')!.textContent).toBe(
      'Portfolios that will trade it',
    );
  });

  it('stamps LIVE when a follower is at a real-money stage behind a paper broker', async () => {
    const report = { ...goLiveReport('momentum_3fa9c21b', true), real_money_books: 1 };
    const live = await open(alpaca(true), { golive: () => Promise.resolve(report) });
    const ticket = live.form.querySelector('.ticket')!;
    expect(ticket.classList).toContain('live');
    expect(ticket.querySelector('app-mode-stamp')!.textContent).toContain('LIVE');
    expect(ticket.textContent).toContain('Real-money portfolios');
    expect(live.form.textContent).toContain('Real money');
    expect(live.form.textContent).not.toContain('No real money moves');
    expect(isHoldDialog(el)).toBe(false);
  });

  it('asks for the typed name when the followers could not be counted and a portfolio trades real money', async () => {
    for (const books of [1, null]) {
      const { form } = await open(
        {
          ...alpaca(true),
          real_money_books: books,
          trades_real_money: books === null ? null : true,
        },
        { golive: () => Promise.reject(new ApiError(500, 'Server error', 'boom')) },
      );
      const ticket = form.querySelector('.ticket')!;
      expect(ticket.querySelector('app-mode-stamp')!.textContent).toContain('LIVE');
      expect(ticket.textContent).toContain('Real-money portfolios');
      expect(ticket.textContent).toContain('Could not be read');
      expect(form.textContent).toContain('treat this approval as real money');
      expect(form.textContent).not.toContain('No real money moves');
      expect(isHoldDialog(el)).toBe(false);
    }
  });

  it('stays PAPER when the check could not run but nothing trades real money', async () => {
    const { form } = await open(alpaca(true), {
      golive: () => Promise.reject(new ApiError(500, 'Server error', 'boom')),
    });
    expect(form.querySelector('.ticket app-mode-stamp')!.textContent).toContain('PAPER');
    expect(form.textContent).toContain('No real money moves');
  });

  it('says an open halt stays in force when approving (REQ-STRAT-XA-4)', async () => {
    const halt = {
      kind: 'kill',
      scope: 'global' as const,
      halt: 'buys' as const,
      portfolio_name: null,
      tripped_at: '2026-12-15T09:00:00+00:00',
    };
    const report = { ...goLiveReport('momentum_3fa9c21b', true), open_halts: [halt] };
    const shown = await open(alpaca(true), { golive: () => Promise.resolve(report) });
    expect(shown.form.textContent).toContain(
      'Trading is stopped on every portfolio. Approving does not restart it.',
    );
  });

  it('asks for the override straight away for an admin override', async () => {
    const promote = vi.fn().mockResolvedValue('forced');
    const { result, form } = await open(alpaca(true), { overrideFirst: true, promote });
    expect(form.textContent).toContain('without passing the check');
    // B2: the words follow the PAPER stamp, and a paper override is never red.
    expect(form.textContent).toContain('Approval ticket');
    // Approval makes Default follow it on paper: the ticket says so (ux-ease flow 5).
    expect(form.querySelector('.ticket')!.textContent).toContain('After approval');
    expect(form.querySelector('.ticket')!.textContent).toContain('Default follows it, Paper');
    expect(form.textContent).toContain('No real money moves');
    expect(form.textContent).not.toMatch(/real orders/i);
    expect(form.querySelector('button[type="submit"]')!.classList).not.toContain('btn-danger');
    answerDialog(fixture, { reason: 'Board approved the early start', typed: 'override' });
    await expect(result).resolves.toBe('forced');
    expect(promote).toHaveBeenCalledWith({
      reason: 'Board approved the early start',
      override: true,
    });
  });
});

describe('the one real-money answer of the system broker', () => {
  const broker = (extra: Partial<BrokerInfo>): BrokerInfo => ({
    kind: 'simulated',
    paper: true,
    allow_live: false,
    credentials_configured: false,
    real_money_books: 0,
    trades_real_money: false,
    ...extra,
  });

  it('is yes for a live broker, a real-money portfolio or an answer that could not be read', () => {
    expect(tradesRealMoney(broker({}))).toBe(false);
    expect(tradesRealMoney(broker({ kind: 'ibkr' }))).toBe(false);
    expect(tradesRealMoney(broker({ kind: 'ibkr', paper: false, trades_real_money: true }))).toBe(
      true,
    );
    expect(tradesRealMoney(broker({ real_money_books: 1, trades_real_money: true }))).toBe(true);
    expect(tradesRealMoney(broker({ real_money_books: null, trades_real_money: null }))).toBe(true);
  });

  it('names each broker by its proper name', () => {
    expect(brokerName(broker({}))).toBe('Simulated, paper money');
    expect(brokerName(broker({ kind: 'alpaca' }))).toBe('Alpaca paper account');
    expect(brokerName(broker({ kind: 'ibkr' }))).toBe('Interactive Brokers paper account');
    expect(brokerName(broker({ kind: 'ibkr', paper: false }))).toBe(
      'Interactive Brokers live account',
    );
  });
});

describe('demoteOptions (UX-24)', () => {
  it('uses one title, message and tone for each step back', () => {
    const pause = demoteOptions('pause', 'Momentum 3fa9');
    expect(pause.title).toBe('Put Momentum 3fa9 back on trial?');
    expect(pause.confirmLabel).toBe('Back on trial');
    expect(pause.tone).toBeUndefined();
    expect(pause.message).toContain(HELD_POSITIONS_LINE);
    const stop = demoteOptions('stop', 'Momentum 3fa9');
    expect(stop.title).toBe('Retire Momentum 3fa9?');
    expect(stop.tone).toBeUndefined();
    expect(stop.confirmLabel).toBe('Retire');
    expect(stop.message).toContain(HELD_POSITIONS_LINE);
  });
});

describe('isGoLiveRefusal', () => {
  it('is true only for a 409 ApiError', () => {
    expect(isGoLiveRefusal(refusal())).toBe(true);
    expect(isGoLiveRefusal(new ApiError(400, 'x', 'y'))).toBe(false);
    expect(isGoLiveRefusal(new Error('x'))).toBe(false);
  });
});

describe('followerBooks (STRAT-GATE-12)', () => {
  const books = [
    { id: 'pf_1', name: 'Main', kind: 'simulated', trading: 'paper', live_stage: 'sim_paper' },
    { id: 'pf_2', name: 'Real', kind: 'broker', trading: 'live', live_stage: 'live_small' },
    { id: 'pf_3', name: 'DEGIRO', kind: 'broker', trading: 'paper', live_stage: null },
  ];

  it('stamps each follow by its portfolio and says its mode, leaving alerts out', () => {
    const follows = [
      { strategy_id: 's1', portfolio_id: 'pf_1', mode: 'paper' },
      { strategy_id: 's1', portfolio_id: 'pf_2', mode: 'auto' },
      { strategy_id: 's1', portfolio_id: 'pf_3', mode: 'approve' },
      { strategy_id: 's1', portfolio_id: null, mode: 'notify' },
      { strategy_id: 's2', portfolio_id: 'pf_2', mode: 'auto' },
    ];
    expect(followerBooks('s1', follows, books)).toEqual([
      { name: 'Main', mode: 'Paper', live: false, stage: 'sim_paper', readOnly: false },
      { name: 'Real', mode: 'Automatic', live: true, stage: 'live_small', readOnly: false },
      { name: 'DEGIRO', mode: 'Approve each trade', live: false, stage: null, readOnly: true },
    ]);
  });

  it('keeps a portfolio it cannot name as a plain line that never reads as paper', () => {
    const out = followerBooks(
      's1',
      [{ strategy_id: 's1', portfolio_id: 'pf_x', mode: 'auto' }],
      [],
    );
    expect(out).toEqual([
      {
        name: 'One of your portfolios',
        mode: 'Automatic',
        live: true,
        stage: null,
        readOnly: false,
      },
    ]);
  });
});

describe('haltLine (REQ-STRAT-XA-4)', () => {
  const halt = (scope: 'global' | 'portfolio') => ({
    kind: 'drawdown',
    scope,
    halt: 'all' as const,
    portfolio_name: null,
    tripped_at: '2026-12-15T09:00:00+00:00',
  });
  const report = (...halts: ReturnType<typeof halt>[]): GoLiveReport => ({
    ...goLiveReport('s', true),
    open_halts: halts,
  });

  it('is empty without a halt, or without a report', () => {
    expect(haltLine(null)).toBe('');
    expect(haltLine(report())).toBe('');
  });

  it('names every portfolio for a global halt, else counts the followers', () => {
    expect(haltLine(report(halt('portfolio'), halt('global')))).toBe(
      'Trading is stopped on every portfolio. Approving does not restart it.',
    );
    expect(haltLine(report(halt('portfolio')))).toBe(
      'Trading is stopped on a portfolio that follows it. Approving does not restart it.',
    );
    expect(haltLine(report(halt('portfolio'), halt('portfolio')))).toBe(
      'Trading is stopped on 2 portfolios that follow it. Approving does not restart it.',
    );
  });
});

describe('tradesYourRealMoney (U-03)', () => {
  const books = [
    { id: 'pf_real', name: 'Real', trading: 'live', live_stage: 'live_small' },
    { id: 'pf_paper', name: 'Main', trading: 'paper', live_stage: 'sim_paper' },
  ] as Parameters<typeof tradesYourRealMoney>[2];
  const follow = (portfolio_id: string | null, mode: string, enabled = true) =>
    [{ strategy_id: 's1', portfolio_id, mode, enabled }] as Parameters<
      typeof tradesYourRealMoney
    >[1];

  it('is true only for a follow of your own that trades a live portfolio', () => {
    expect(tradesYourRealMoney('s1', follow('pf_real', 'auto'), books)).toBe(true);
    expect(tradesYourRealMoney('s1', follow('pf_real', 'approve'), books)).toBe(true);
    expect(tradesYourRealMoney('s1', follow('pf_paper', 'paper'), books)).toBe(false);
    expect(tradesYourRealMoney('s1', follow(null, 'notify'), books)).toBe(false);
    expect(tradesYourRealMoney('s1', follow('pf_real', 'auto', false), books)).toBe(false);
    expect(tradesYourRealMoney('s2', follow('pf_real', 'auto'), books)).toBe(false);
    expect(tradesYourRealMoney('s1', [], books)).toBe(false);
  });

  it('never hides real money of your own: an unknown portfolio counts as live', () => {
    expect(tradesYourRealMoney('s1', follow('pf_gone', 'auto'), books)).toBe(true);
  });
});

describe('recordBooks (REQ-LEAD-GAP-2)', () => {
  const books = [
    { id: 'pf_1', name: 'Main', trading: 'paper', live_stage: 'sim_paper' },
    { id: 'pf_2', name: 'Real', trading: 'live', live_stage: 'live_small' },
    { id: 'pf_3', name: 'Scale', trading: 'live', live_stage: 'live_scale' },
    { id: 'pf_4', name: 'Alerts', trading: 'live', live_stage: 'live_small' },
  ];

  it('lists your portfolios that trade the strategy once each, real money first', () => {
    const follows = [
      { strategy_id: 's1', portfolio_id: 'pf_1', mode: 'paper' },
      { strategy_id: 's1', portfolio_id: 'pf_2', mode: 'auto' },
      { strategy_id: 's1', portfolio_id: 'pf_2', mode: 'auto' },
      { strategy_id: 's1', portfolio_id: 'pf_3', mode: 'approve' },
      { strategy_id: 's1', portfolio_id: 'pf_4', mode: 'notify' },
      { strategy_id: 's2', portfolio_id: 'pf_3', mode: 'auto' },
    ];
    expect(recordBooks('s1', follows, books)).toEqual([
      { id: 'pf_2', name: 'Real' },
      { id: 'pf_3', name: 'Scale' },
      { id: 'pf_1', name: 'Main' },
    ]);
  });

  it('leaves out a portfolio you cannot see', () => {
    expect(
      recordBooks('s1', [{ strategy_id: 's1', portfolio_id: 'pf_9', mode: 'auto' }], books),
    ).toEqual([]);
  });
});
