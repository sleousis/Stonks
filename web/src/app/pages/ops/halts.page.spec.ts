import { provideRouter } from '@angular/router';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, computed, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { HaltView, MeView } from '../../api/models';
import type { PortfolioRef } from '../../api/portfolios.service';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { BROKER_RUNBOOK_URL } from '../../core/halts/broker-runbook';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { ToastService } from '../../core/notify/toast.service';
import { StopTradingService } from '../../core/halts/stop-trading.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { ADMIN, TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../testing/http';
import { refreshFails } from '../../../testing/refresh';
import { actorText } from '../../core/halts/halt-view';
import { HaltsPage, endedText, sortHalts } from './halts.page';
import { book } from '../../../testing/portfolio-fixtures';
import { DataHoldsPanel } from '../data/data-holds-panel';
import { ControlsReviewCard } from './controls-review-card';
import { StrategyStopsPanel } from './strategy-stops-panel';

/** The panels below the halts have their own specs: stubbed here, so this one reads only halts. */
@Component({ selector: 'app-strategy-stops-panel', template: '' })
class StopsStub {}
@Component({ selector: 'app-data-holds-panel', template: '<p>data holds</p>' })
class HoldsStub {}
@Component({ selector: 'app-controls-review-card', template: '' })
class ReviewStub {}

function halt(over: Partial<HaltView>): HaltView {
  return {
    id: 1,
    kind: 'kill',
    scope: 'global',
    user_id: null,
    portfolio_id: null,
    halt: 'all',
    reason: 'Broker outage',
    tripped_by: 'usr_owner',
    tripped_at: '2026-09-26T09:00:00Z',
    expires_on: null,
    cleared_at: null,
    cleared_by: null,
    clear_reason: null,
    active: true,
    // The server always says it.
    real_money: false,
    ...over,
  };
}

const KILL = halt({});
const BREAKER = halt({
  id: 2,
  kind: 'drawdown',
  scope: 'portfolio',
  portfolio_id: 'pf_default',
  halt: 'buys',
  reason: 'Value 21% below peak',
  tripped_by: 'rule:circuit_breaker',
});
const OLD = halt({
  id: 3,
  kind: 'operational',
  reason: 'Stale data',
  active: false,
  cleared_at: '2026-09-20T10:00:00Z',
  cleared_by: 'service:health',
  clear_reason: 'health passed',
});

describe('HaltsPage', () => {
  let fixture: ComponentFixture<HaltsPage>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.fn>;
  let stepUp: ReturnType<typeof vi.fn>;

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  const isHalts = (r: { url: string }) => r.url.split('?')[0] === '/api/halts';

  /** Flush every pending GET /api/halts: the page reads all halts, the banner state the active ones. */
  async function flushAll(all: HaltView[]): Promise<void> {
    let pending = http.match(isHalts);
    for (let i = 0; i < 200 && pending.length === 0; i++) {
      await tick(1);
      pending = http.match(isHalts);
    }
    if (!pending.length) throw new Error('no GET /api/halts request');
    // A read can start another (the page follows the app-wide halt state), so
    // keep answering until the page is quiet.
    for (let round = 0; round < 5 && pending.length; round++) {
      await tick(5);
      pending = [...pending, ...http.match(isHalts)];
      for (const req of pending) {
        const everything = req.request.urlWithParams.includes('include_cleared=true');
        req.flush(page(everything ? all : all.filter((h) => h.active)));
      }
      await settle();
      pending = http.match(isHalts);
    }
  }

  function button(text: string): HTMLButtonElement | undefined {
    return [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
  }

  async function setup(
    me: MeView = ADMIN,
    portfolios: PortfolioRef[] = [],
    halts: HaltView[] = [KILL, BREAKER, OLD],
    noBook = false,
  ): Promise<void> {
    confirm = vi.fn().mockResolvedValue(true);
    stepUp = vi.fn().mockResolvedValue(true);
    const options = signal(portfolios);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ConfirmService, useValue: { confirm } },
        { provide: StepUpService, useValue: { ensure: stepUp } },
        {
          provide: PortfolioContextService,
          useValue: {
            options,
            current: computed(() => options().find((p) => p.is_default) ?? options()[0] ?? null),
            nameOf: (id: string) => options().find((p) => p.id === id)?.name ?? 'Portfolio',
            load: () => Promise.resolve(),
            state: () => 'ready',
            noBook: () => noBook,
          },
        },
      ],
    });
    TestBed.overrideComponent(HaltsPage, {
      remove: { imports: [StrategyStopsPanel, ControlsReviewCard, DataHoldsPanel] },
      add: { imports: [StopsStub, ReviewStub, HoldsStub] },
    });
    http = TestBed.inject(HttpTestingController);
    const signingIn = TestBed.inject(SessionService).load();
    // A fresh code: the resume ticket asks for none (the stale case is in resume-sheet.spec.ts).
    (await nextRequest(http, '/api/auth/me')).flush({ ...me, mfa_fresh: true });
    await signingIn;
    fixture = TestBed.createComponent(HaltsPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    if (me.role === 'admin') {
      // An admin sees halts others started: the page reads people's names.
      (await nextRequest(http, '/api/auth/users')).flush(
        page([{ id: 'usr_owner', display_name: 'Olive' }]),
      );
    }
    await flushAll(halts);
  }

  afterEach(() => http.verify());

  describe('as an admin', () => {
    beforeEach(() => setup(ADMIN));

    it('keeps the open halts when a refresh fails, and says how old they are', async () => {
      await refreshFails(fixture, http, '/api/halts');
      expect(el.querySelector('[aria-labelledby="active-title"]')!.textContent).toContain(
        'Broker outage',
      );
      expect(el.querySelector('app-refresh-note')!.textContent).toContain('Could not refresh');
    });

    it('lists active halts with their way out, and past halts below', () => {
      const active = el.querySelector('[aria-labelledby="active-title"]')!;
      expect(active.textContent).toContain('Trading stopped');
      expect(active.textContent).toContain('Stop trading');
      expect(active.textContent).toContain('Broker outage');
      // No portfolio names known to an admin here: still no ids (UX-17).
      expect(active.textContent).toContain('One portfolio');
      expect(active.textContent).not.toContain('pf_default');
      // "Stops: New buys", not "Buys only" (UX-66).
      expect(active.textContent).toContain('New buys');
      expect(active.textContent).not.toContain('Buys only');
      expect(button('Resume trading')).toBeDefined();
      expect(button('Clear')).toBeDefined();
      // More than one active halt: a Sort by control, newest first.
      const sort = active.querySelector<HTMLSelectElement>('#halt-sort')!;
      expect(sort.value).toBe('newest');

      // Who started it in words, with the time, never an id (AO-17).
      expect(active.textContent).toContain('Olive, ');
      expect(active.textContent).toContain('Automatic, ');
      expect(active.textContent).not.toContain('usr_owner');
      expect(active.textContent).not.toContain('rule:circuit_breaker');

      const past = el.querySelector('[aria-labelledby="past-title"]')!;
      expect(past.textContent).toContain('Operational');
      // Kind, when and how long in the row; who and why in its detail.
      const heads = [...past.querySelectorAll('thead th')].map((th) => th.textContent?.trim());
      expect(heads.slice(0, 4)).toEqual(['Kind', 'Started', 'Lasted', 'Scope']);
      past.querySelector<HTMLButtonElement>('.row-toggle')!.click();
      fixture.detectChanges();
      expect(past.textContent).toContain('Automatic, ');
      expect(past.textContent).not.toContain('service:health');
      expect(past.textContent).toContain('health passed');
    });

    it('says what each past halt stopped (REQ-EXEC-HALT-11)', () => {
      const past = el.querySelector('[aria-labelledby="past-title"]')!;
      const heads = [...past.querySelectorAll('thead th')].map((th) => th.textContent?.trim());
      expect(heads).toContain('Stops');
      expect(past.textContent).toContain('All new orders');
    });

    it('links to stopping at the broker when Stonks is down (REQ-PORT-HALT-24)', () => {
      const link = el.querySelector<HTMLAnchorElement>(`a[href="${BROKER_RUNBOOK_URL}"]`)!;
      expect(link.textContent).toContain('How to stop at your broker');
    });

    it('shows each cancel at the broker with its result and next step (REQ-PORT-HALT-9)', async () => {
      const cancel = (client_id: string, status: string, next_step: string | null) => ({
        client_id,
        portfolio_id: 'pf_default',
        ticker: 'AAPL.US',
        side: 'sell',
        quantity: 5,
        at: '2026-09-26T09:00:01Z',
        status,
        next_step,
      });
      const kill = halt({
        cancels: [
          cancel('a', 'confirmed', null),
          cancel('b', 'failed', 'by_hand'),
        ] as HaltView['cancels'],
      });
      TestBed.inject(HaltStateService).add(kill);
      TestBed.tick();
      await flushAll([kill, BREAKER, OLD]);
      const list = el.querySelector('app-halt-cancels')!;
      expect(list.querySelector('.sum')!.textContent).toBe(
        '1 order at your broker is NOT cancelled. 1 order at your broker is cancelled.',
      );
      const rows = [...list.querySelectorAll('li')].map((li) =>
        li.textContent!.replace(/\s+/g, ' ').trim(),
      );
      expect(rows[0]).toContain('Sell 5 AAPL.US');
      expect(rows[0]).toContain('Not cancelled');
      expect(rows[0]).toContain('Cancel it at your broker.');
      expect(rows[1]).toContain('Cancelled');
    });

    it('folds Stop trading to a small link while a kill switch covers everything (AO-18)', () => {
      const open = TestBed.inject(StopTradingService).open;
      expect(el.querySelector('#kill-reason')).toBeNull();
      expect(button('Engage kill switch')).toBeUndefined();
      expect(el.querySelector('[aria-labelledby="kill-title"]')).toBeNull();
      const stop = button('Stop trading…')!;
      expect(stop.classList).not.toContain('btn-danger');
      stop.click();
      expect(open()).toBe(true);
      expect(http.match('/api/halts/kill')).toEqual([]);
    });

    it('reloads when the app-wide halt state changes, e.g. Stop trading in the strip (UX-45)', async () => {
      const fromStrip = halt({ id: 20, reason: 'From the strip', tripped_by: 'usr_admin' });
      TestBed.inject(HaltStateService).add(fromStrip);
      TestBed.tick();
      await flushAll([KILL, BREAKER, OLD, fromStrip]);
      expect(el.querySelector('[aria-labelledby="active-title"]')!.textContent).toContain(
        'From the strip',
      );
    });

    it('turns the page head red while a kill switch is on (UX-51)', () => {
      expect(el.querySelector('app-page-header')!.classList).toContain('kill-on');
    });

    it('shows a failed resume check and needs an override, even on paper (23.15)', async () => {
      button('Resume trading')!.click();
      await settle();
      const checks = await nextRequest(http, '/api/halts/1/resume-checks');
      checks.flush({
        halt_id: 1,
        passed: false,
        checks: [
          {
            name: 'gateway_up',
            passed: false,
            detail: 'the broker did not answer',
            portfolio_id: 'pf_default',
          },
        ],
      });
      await settle();
      const form = el.querySelector<HTMLFormElement>('app-resume-sheet form')!;
      expect(form.textContent).toContain('Gateway up');
      expect(form.textContent).toContain('the broker did not answer');
      const submit = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
      expect(submit.disabled).toBe(true);
      const override = form.querySelector<HTMLInputElement>('#resume-override')!;
      override.checked = true;
      override.dispatchEvent(new Event('change'));
      fixture.detectChanges();
      expect(submit.disabled).toBe(false);
      submit.click();
      fixture.detectChanges();
      const post = await nextRequest(http, '/api/halts/1/resume', 'POST');
      expect(post.request.body).toEqual({ reason: 'Resumed by me.', override_checks: true });
      post.flush({ ...KILL, active: false, cleared_by: 'usr_owner' });
      await flushAll([BREAKER]);
    });

    it('never shows the checks of an earlier opening of the sheet', async () => {
      button('Resume trading')!.click();
      await settle();
      const cancel = [...el.querySelectorAll<HTMLButtonElement>('app-resume-sheet button')].find(
        (b) => b.textContent?.trim() === 'Cancel',
      )!;
      cancel.click();
      await settle();
      button('Resume trading')!.click();
      await settle();
      const [first, second] = http.match('/api/halts/1/resume-checks');
      second.flush({
        halt_id: 1,
        passed: false,
        checks: [{ name: 'gateway_up', passed: false, detail: 'down', portfolio_id: null }],
      });
      await settle();
      // The slow answer from the first opening lands last: it must not win.
      first.flush({ halt_id: 1, passed: true, checks: [] });
      await settle();
      const form = el.querySelector<HTMLFormElement>('app-resume-sheet form')!;
      expect(form.textContent).toContain('down');
      expect(form.querySelector('#resume-override')).not.toBeNull();
    });

    it('resumes a paper stop in one tap: no phrase, no checks, no code (PORT3)', async () => {
      button('Resume trading')!.click();
      await settle();
      (await nextRequest(http, '/api/halts/1/resume-checks')).flush({
        halt_id: 1,
        passed: true,
        checks: [],
      });
      await settle();
      const form = el.querySelector<HTMLFormElement>('app-resume-sheet form')!;
      expect(form.textContent).not.toContain('Nothing to check');
      expect(form.querySelector('#resume-typed')).toBeNull();
      // A ticket: scope, what starts again, and the stamp.
      const ticket = form.querySelector('[aria-label="Resume trading"]')!;
      expect(ticket.textContent).toContain('Every portfolio');
      expect(ticket.textContent).toContain('All new orders');
      expect(ticket.textContent).toContain('Broker outage');
      expect(ticket.querySelector('.stamp')!.textContent).toContain('PAPER');
      const submit = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
      expect(submit.disabled).toBe(false);
      submit.click();
      fixture.detectChanges();

      const post = await nextRequest(http, '/api/halts/1/resume', 'POST');
      // Paper: the reason only, no fresh code and no typed words.
      expect(stepUp).not.toHaveBeenCalled();
      expect(post.request.body).toEqual({ reason: 'Resumed by me.' });
      post.flush({ ...KILL, active: false, cleared_by: 'usr_owner' });
      await flushAll([BREAKER]);
      expect(button('Resume trading')).toBeUndefined();
      expect(TestBed.inject(HaltStateService).kills()).toEqual([]);
    });

    it('sends one resume for a double tap and names what started again (REQ-UX-MONEY-12, REQ-UX-SAFE-11)', async () => {
      button('Resume trading')!.click();
      await settle();
      (await nextRequest(http, '/api/halts/1/resume-checks')).flush({
        halt_id: 1,
        passed: true,
        checks: [],
      });
      await settle();
      const submit = el.querySelector<HTMLButtonElement>(
        'app-resume-sheet form button[type="submit"]',
      )!;
      submit.click();
      submit.click();
      await settle();
      // The row's Resume stays off until the answer.
      expect(button('Resume trading')!.disabled).toBe(true);
      const posts = http.match((r) => r.url === '/api/halts/1/resume');
      expect(posts.length).toBe(1);
      posts[0].flush({ ...KILL, active: false, cleared_by: 'usr_owner' });
      await flushAll([BREAKER]);
      const toasts = TestBed.inject(ToastService).toasts();
      expect(toasts.map((x) => x.message)).toContain(
        'Trading resumed. Every portfolio: orders go out again from the next trading run.',
      );
    });

    it('announces halt changes through a live region (REQ-PORT-UX-11)', () => {
      const live = el.querySelector('[aria-live="polite"].halt-announce')!;
      expect(live.textContent).toContain('Trading is stopped.');
    });

    it('says "Halt state unknown" in a warning when halts cannot be read, never clear (REQ-PORT-UX-12)', async () => {
      const state = TestBed.inject(HaltStateService);
      const reading = state.refresh();
      (await nextRequest(http, '/api/halts')).flush(
        { title: 'x', status: 503 },
        { status: 503, statusText: 'down' },
      );
      await reading;
      await settle();
      const warn = el.querySelector('.halt-unknown[data-tone="warn"]')!;
      expect(warn.textContent).toContain('Halt state unknown');
      expect(warn.textContent).toContain('Do not assume trading is running');
    });

    it('clears a breaker halt with a reason, on the same ticket as a resume (F8)', async () => {
      button('Clear')!.click();
      await settle();
      const form = el.querySelector<HTMLFormElement>('app-resume-sheet form')!;
      const ticket = form.querySelector('.ticket')!;
      expect(ticket.textContent).toContain('Drawdown');
      expect(ticket.querySelector('.stamp')!.textContent).toContain('PAPER');
      const submit = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
      // No real-money portfolio under this halt: the primary button, never red.
      expect(submit.classList).toContain('btn-primary');
      expect(submit.classList).not.toContain('btn-danger');
      const reason = form.querySelector<HTMLTextAreaElement>('#resume-reason')!;
      reason.value = 'Reviewed the drawdown';
      reason.dispatchEvent(new Event('input'));
      fixture.detectChanges();
      submit.click();
      await settle();
      const post = await nextRequest(http, '/api/halts/2/clear', 'POST');
      expect(post.request.body).toEqual({ reason: 'Reviewed the drawdown' });
      post.flush({ ...BREAKER, active: false });
      await flushAll([KILL]);
      expect(button('Clear')).toBeUndefined();
    });
  });

  describe('with real money', () => {
    beforeEach(() =>
      setup(
        ADMIN,
        [book({ id: 'pf_live', name: 'Live book', is_default: true, trading: 'live' })],
        [{ ...KILL, real_money: true }, BREAKER, OLD],
      ),
    );

    it('stamps a real-money halt LIVE in the list, and only that one (OPS-XC-7)', () => {
      const active = el.querySelector('[aria-labelledby="active-title"]')!;
      const halts = [...active.querySelectorAll('.halt')];
      const stamped = halts.filter((h) =>
        h.querySelector('app-mode-stamp .stamp[data-mode="live"]'),
      );
      expect(stamped.length).toBeGreaterThan(0);
      expect(stamped[0].textContent).toContain('real money');
      const past = el.querySelector('[aria-labelledby="past-title"]')!;
      expect([...past.querySelectorAll('thead th')].map((th) => th.textContent?.trim())).toContain(
        'Money',
      );
    });

    it('stamps no paper halt LIVE (OPS-XC-7)', () => {
      // OLD is a past paper halt: its row reads PAPER.
      const past = el.querySelector('[aria-labelledby="past-title"]')!;
      expect(past.querySelector('.stamp[data-mode="live"]')).toBeNull();
    });

    it('restarts real money on the live ticket: brass, never red (F8)', async () => {
      button('Resume trading')!.click();
      await settle();
      (await nextRequest(http, '/api/halts/1/resume-checks')).flush({
        halt_id: 1,
        passed: true,
        checks: [],
      });
      await settle();
      const form = el.querySelector<HTMLFormElement>('app-resume-sheet form')!;
      expect(form.querySelector('.ticket')!.classList).toContain('live');
      const submit = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
      expect(submit.classList).toContain('btn-live');
      expect(submit.classList).not.toContain('btn-danger');
    });

    it('resumes only with a reason, the typed words and after a step-up', async () => {
      button('Resume trading')!.click();
      await settle();
      (await nextRequest(http, '/api/halts/1/resume-checks')).flush({
        halt_id: 1,
        passed: true,
        checks: [],
      });
      await settle();
      const form = el.querySelector<HTMLFormElement>('app-resume-sheet form')!;
      expect(form.querySelector('[aria-label="Resume trading"] .stamp')!.textContent).toContain(
        'LIVE',
      );
      const type = (sel: string, text: string) => {
        const input = form.querySelector<HTMLInputElement | HTMLTextAreaElement>(sel)!;
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
      };
      const submit = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
      type('#resume-reason', 'Broker back');
      type('#resume-typed', 'resume');
      expect(submit.disabled).toBe(true);
      type('#resume-typed', 'RESUME TRADING');
      expect(submit.disabled).toBe(false);
      submit.click();
      fixture.detectChanges();

      const post = await nextRequest(http, '/api/halts/1/resume', 'POST');
      expect(stepUp).toHaveBeenCalledWith('Resume trading');
      expect(post.request.body).toEqual({ confirmation: 'RESUME TRADING', reason: 'Broker back' });
      post.flush({ ...KILL, active: false, cleared_by: 'usr_owner' });
      await flushAll([BREAKER]);
    });
  });

  describe('as a trader', () => {
    const BOOKS: PortfolioRef[] = [
      book({ id: 'pf_default', name: 'Main book', is_default: true }),
      book({ id: 'pf_2', name: 'Crypto book' }),
    ];

    beforeEach(() => setup(TRADER, BOOKS));

    it('names portfolios, never ids', () => {
      // Scope column names the portfolio, not its id.
      const active = el.querySelector('[aria-labelledby="active-title"]')!;
      expect(active.textContent).toContain('Portfolio Main book');
      expect(active.textContent).not.toContain('pf_default');
    });

    it('cannot resume a global kill switch but can clear its own breaker', () => {
      const global = [...el.querySelectorAll<HTMLElement>('.halt')].find((h) =>
        h.textContent?.includes('Broker outage'),
      )!;
      expect(global.querySelector('button')).toBeNull();
      expect(global.textContent).toContain('Admins only.');
      expect(button('Clear')!.disabled).toBe(false);
      expect(el.querySelector('[aria-labelledby="active-title"]')!.textContent).toContain(
        'Trading stopped',
      );
    });
  });

  describe('as a trader with no kill switch on', () => {
    beforeEach(() =>
      setup(
        TRADER,
        [book({ id: 'pf_default', name: "Jamie's paper portfolio", is_default: true })],
        [BREAKER, OLD],
      ),
    );

    it('keeps Stop trading to one line pointing at the bar, no second red Stop (F86)', () => {
      const line = el.querySelector('.kill-more')!;
      expect(line.textContent).toContain("It starts on Jamie's paper portfolio.");
      expect(line.textContent).toContain('also in the bar at the top of every page');
      expect(line.textContent).not.toContain(';');
      // No real money here: no word about typed phrases.
      expect(line.textContent).not.toContain('RESUME TRADING');
      expect(el.querySelector('[aria-labelledby="kill-title"]')).toBeNull();
      expect(button('Stop trading…')!.classList).not.toContain('btn-danger');
    });

    it('says not halted once: no empty past section, no Refresh (F87)', () => {
      expect(el.querySelector('app-page-header')?.textContent).toContain('Stop and resume');
      expect(button('Refresh')).toBeUndefined();
      expect(el.textContent).not.toContain('None active');
      expect(el.textContent).not.toContain('No past halts');
    });
  });

  describe('as a first-time trader with no portfolio (REQ-PORT-UX-14)', () => {
    beforeEach(() => setup(TRADER, [], [], true));

    it('says what shows here and offers one way to open a paper portfolio', () => {
      const empty = el.querySelector('app-no-book')!;
      expect(empty).not.toBeNull();
      expect(empty.textContent).toContain('the stop and the way to resume it show here');
      const links = [...empty.querySelectorAll('a')];
      expect(links.map((a) => a.textContent?.trim())).toEqual(['Open a paper portfolio']);
    });
  });

  describe('as a viewer', () => {
    beforeEach(() => setup({ ...TRADER, role: 'viewer', scopes: ['read'] }));

    it('reads the halts with no way to stop, resume or clear (REQ-PORT-UX-7)', () => {
      expect(el.querySelectorAll('.halt')).toHaveLength(2);
      expect(el.textContent).toContain('Broker outage');
      for (const name of ['Stop trading…', 'Resume trading', 'Clear']) {
        expect(button(name), name).toBeUndefined();
      }
      const notes = [...el.querySelectorAll('.permission-note')].map((n) =>
        n.textContent?.replace(/\s+/g, ' ').trim(),
      );
      // A global kill is the admins', a breaker and the stop are a trader's.
      expect(notes).toHaveLength(3);
      expect(notes.filter((n) => n?.startsWith('Admins only.'))).toHaveLength(1);
      expect(notes.at(-1)).toContain('Stop trading: Traders and admins only.');
    });
  });
});

describe('halt actor words (AO-17)', () => {
  it('says You, a name, Another person or Automatic, never an id', () => {
    const names = new Map([['usr_2', 'Jamie']]);
    expect(actorText('user:usr_1', 'usr_1')).toBe('You');
    expect(actorText('user:usr_2', 'usr_1', names)).toBe('Jamie');
    expect(actorText('user:usr_40c14a8cc23e', 'usr_1')).toBe('Another person');
    expect(actorText('rule:circuit_breaker', 'usr_1')).toBe('Automatic');
    expect(actorText('service:health', 'usr_1')).toBe('Automatic');
    expect(actorText('system', 'usr_1')).toBe('Automatic');
  });

  it('says Expired for a halt that ran out', () => {
    expect(endedText(halt({ cleared_by: null, cleared_at: null }), 'usr_1')).toBe('Expired');
    expect(
      endedText(halt({ cleared_by: 'user:usr_1', cleared_at: '2026-09-20T10:00:00Z' }), 'usr_1'),
    ).toMatch(/^You, /);
  });

  it('names where a halt was resumed outside the console (REQ-UX-XAREA-3)', () => {
    const at = '2026-09-20T10:00:00Z';
    expect(
      endedText(
        halt({ cleared_by: 'user:usr_1', cleared_at: at, cleared_source: 'telegram' }),
        'usr_1',
      ),
    ).toMatch(/^You, in Telegram, /);
    expect(
      endedText(
        halt({ cleared_by: 'user:usr_1', cleared_at: at, cleared_source: 'console' }),
        'usr_1',
      ),
    ).toMatch(/^You, \d/);
  });
});

describe('active halt order (old table initialSort tripped_at desc)', () => {
  const older = halt({ id: 3, kind: 'drawdown', tripped_at: '2026-09-20T09:00:00Z' });
  const newer = halt({ id: 1, kind: 'kill', tripped_at: '2026-09-26T09:00:00Z' });
  const scope = () => 'Everyone';

  it('puts the newest halt first by default, whatever order the API sends', () => {
    expect(sortHalts([older, newer], 'newest', scope).map((h) => h.id)).toEqual([1, 3]);
    expect(sortHalts([newer, older], 'oldest', scope).map((h) => h.id)).toEqual([3, 1]);
  });

  it('sorts by kind, as the Kind column could', () => {
    // Drawdown before Stop trading, in the words the page shows.
    expect(sortHalts([newer, older], 'kind', scope).map((h) => h.id)).toEqual([3, 1]);
  });
});
