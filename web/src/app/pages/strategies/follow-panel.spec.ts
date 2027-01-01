import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { activeLanguage } from '../../core/i18n/language';
import { loadGreek } from '../../core/i18n/translate';
import { ToastService } from '../../core/notify/toast.service';
import { MODES, ON_TRIAL_RULE } from '../../shared/governance-labels';
import { RISK_POINTS } from '../../shared/risk-notice';
import { serverSaysMoved } from '../../../testing/console-events';
import { nextRequest, page, tick } from '../../../testing/http';
import { sub } from '../../../testing/home-fixtures';
import { book } from '../../../testing/portfolio-fixtures';
import { FollowPanel } from './follow-panel';

const MAIN = book({ id: 'pf_1', name: 'Main', is_default: true });
const SWING = book({ id: 'pf_2', name: 'Swing' });

describe('FollowPanel', () => {
  let fixture: ComponentFixture<FollowPanel>;
  let controller: HttpTestingController;
  let allowed: boolean;

  beforeEach(() => {
    allowed = true;
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockImplementation(() => allowed);
    vi.spyOn(session, 'whyNot').mockImplementation(() =>
      allowed ? null : 'Traders and admins only.',
    );
  });

  afterEach(() => {
    // A followed strategy shows its mute switch, which reads the preferences.
    controller
      .match((r) => r.url.split('?')[0] === '/api/notifications/preferences')
      .forEach((r) => r.flush({ muted_strategies: [] }));
    controller.match((r) => r.url.startsWith('/api/subscriptions/notes'));
    controller.match((r) => r.url.startsWith('/api/buyable'));
    controller.verify();
  });

  async function render(subs = [sub({ strategy_id: 'other' })], books = [MAIN, SWING]) {
    fixture = TestBed.createComponent(FollowPanel);
    fixture.componentRef.setInput('strategyId', 'mom');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/portfolios')).flush(page(books));
    (await nextRequest(controller, '/api/subscriptions')).flush(page(subs));
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function button(el: HTMLElement, text: string) {
    return [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!;
  }

  function pick(el: HTMLElement, value: string) {
    el.querySelector<HTMLInputElement>(`input[value="${value}"]`)!.click();
    fixture.detectChanges();
  }

  it('offers Alerts only or Paper, never the gated modes', async () => {
    const el = await render();
    const values = [...el.querySelectorAll<HTMLInputElement>('input[type=radio]')].map(
      (r) => r.value,
    );
    expect(values).toEqual(['notify', 'paper']);
    // The same words as Today's mode switch (UX-31).
    const labels = [...el.querySelectorAll('.mode strong')].map((s) => s.textContent!.trim());
    expect(labels).toEqual(
      MODES.filter((m) => m.value === 'notify' || m.value === 'paper').map((m) => m.label),
    );
    expect(el.querySelector('input[value="auto"], input[value="approve"]')).toBeNull();
  });

  it('names the modes in the language of the reader', async () => {
    await loadGreek();
    activeLanguage.set('el');
    try {
      const el = await render();
      const modes = el.querySelector('.modes')!.textContent!;
      expect(modes).toContain('Μόνο ειδοποιήσεις');
      expect(modes).not.toContain('Alerts only');
      expect(modes).not.toContain(MODES[0].help);
    } finally {
      activeLanguage.set('en');
    }
  });

  it('names the author and links the current risk notice (REQ-QUAL-COMP-6)', async () => {
    fixture = TestBed.createComponent(FollowPanel);
    fixture.componentRef.setInput('strategyId', 'mom');
    fixture.componentRef.setInput('author', 'Dora');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/portfolios')).flush(page([MAIN]));
    (await nextRequest(controller, '/api/subscriptions')).flush(page([]));
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.author')!.textContent).toContain('Made by Dora.');
    const link = el.querySelector<HTMLAnchorElement>('.author a')!;
    expect(link.getAttribute('href')).toBe('/legal/risk');
    expect(link.textContent!.trim()).toBe('Read the risk notice');
  });

  it('says when nobody is on record as the author', async () => {
    const el = await render([]);
    expect(el.querySelector('.author')!.textContent).toContain('Its author is not recorded.');
  });

  it('shows the risk notice again before the first follow (REQ-ACCT-REG-7)', async () => {
    const confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(false);
    const el = await render([]);
    button(el, 'Follow').click();
    await tick();
    expect(confirm).toHaveBeenCalledTimes(1);
    const options = confirm.mock.calls[0][0];
    expect(options.points).toEqual([...RISK_POINTS]);
    expect(options.link).toEqual({ label: 'Read the risk notice', href: '/legal/risk' });
    controller.expectNone((r) => r.method === 'POST');

    confirm.mockResolvedValue(true);
    button(el, 'Follow').click();
    (await nextRequest(controller, '/api/subscriptions', 'POST')).flush(
      sub({ strategy_id: 'mom', mode: 'notify', portfolio_id: null }),
    );
    (await nextRequest(controller, '/api/subscriptions')).flush(page([]));
    await tick();
  });

  it('asks nothing when you already follow a strategy', async () => {
    const confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm');
    const el = await render();
    button(el, 'Follow').click();
    (await nextRequest(controller, '/api/subscriptions', 'POST')).flush(sub());
    (await nextRequest(controller, '/api/subscriptions')).flush(page([]));
    await tick();
    expect(confirm).not.toHaveBeenCalled();
  });

  it('says before a follow what the picked portfolio does differently (REQ-FLOW-TEST-3)', async () => {
    const el = await render([]);
    (await nextRequest(controller, '/api/subscriptions/notes')).flush({
      portfolios: [
        { portfolio_id: 'pf_1', own_exits_ignored: true, scores_differ: false },
        { portfolio_id: 'pf_2', own_exits_ignored: false, scores_differ: true },
      ],
    });
    await tick();
    fixture.detectChanges();
    const notes = () => [...el.querySelectorAll('.book-note')].map((n) => n.textContent!.trim());
    expect(notes()).toEqual([]); // alerts only: no portfolio takes part
    pick(el, 'paper');
    expect(notes()).toEqual([
      "This portfolio picks the sizes itself and ignores the strategy's own stops and sizing.",
    ]);
    const select = el.querySelector<HTMLSelectElement>('#follow-portfolio')!;
    select.value = 'pf_2';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(notes()).toHaveLength(1);
    expect(notes()[0]).toContain('not on the same scale');
  });

  it('says who sets the sizes and where a pair cannot short (REQ-FLOW-BLOCK-9, -11)', async () => {
    const el = await render([]);
    (await nextRequest(controller, '/api/subscriptions/notes')).flush({
      portfolios: [
        {
          portfolio_id: 'pf_1',
          own_exits_ignored: false,
          scores_differ: false,
          own_sizes_ignored: true,
          shorts_not_allowed: true,
        },
      ],
    });
    await tick();
    pick(el, 'paper');
    fixture.detectChanges();
    const notes = [...el.querySelectorAll('.book-note')].map((n) => n.textContent!.trim());
    expect(notes).toEqual([
      'This portfolio sets the sizes, because it follows more than one strategy.',
      'This portfolio does not allow short positions, so only the buying side of the pair trades.',
    ]);
  });

  it('says before a follow what you may not buy with real money (REQ-LEAD-COST-5)', async () => {
    const el = await render([]);
    const ask = await nextRequest(controller, '/api/buyable');
    expect(ask.request.urlWithParams).toContain('strategy_id=mom');
    ask.flush({
      checked: true,
      buyable: false,
      asked: 3,
      blocked: 1,
      names: [{ ticker: 'SPY.US', reason: 'it has no key information document' }],
    });
    await tick();
    fixture.detectChanges();
    const check = el.querySelector('app-buy-check')!;
    expect(check.textContent).toContain('SPY.US');
    expect(check.textContent).toContain('it has no key information document');
    expect(check.textContent).toContain('You can still try it on paper.');
    expect(button(el, 'Follow').disabled).toBe(false); // on paper it only informs
  });

  it('lists each stop or gate its author switched off (REQ-FLOW-WIRE-6)', async () => {
    const el = await render([]);
    (await nextRequest(controller, '/api/subscriptions/notes')).flush({
      portfolios: [],
      off: [
        { en: 'Market is calm', el: '' },
        { en: 'Sell when', el: '' },
      ],
    });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.off-steps')?.textContent?.trim()).toBe(
      'These steps are off, so they will not act: Market is calm, Sell when.',
    );
  });

  it('follows for alerts only', async () => {
    const el = await render();
    button(el, 'Follow').click();
    const req = await nextRequest(controller, '/api/subscriptions', 'POST');
    expect(req.request.body).toEqual({ strategy_id: 'mom', mode: 'notify', portfolio_id: null });
    req.flush(sub({ strategy_id: 'mom', mode: 'notify', portfolio_id: null }));
    (await nextRequest(controller, '/api/subscriptions')).flush(
      page([sub({ strategy_id: 'mom', mode: 'notify', portfolio_id: null })]),
    );
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.lead')!.textContent!.trim()).toBe('You follow it for alerts.');
    expect(
      el.querySelector<HTMLInputElement>('app-follow-control input[value="notify"]')!.checked,
    ).toBe(true);
    // The switch reads Following, never a second "Alerts" (NB-12).
    expect(el.querySelector('app-follow-control .state')?.textContent).toContain('Following');
  });

  it('paper trades in the portfolio you pick', async () => {
    const el = await render();
    pick(el, 'paper');
    const select = el.querySelector<HTMLSelectElement>('#follow-portfolio')!;
    expect(select.value).toBe('pf_1');
    select.value = 'pf_2';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    button(el, 'Follow').click();
    const req = await nextRequest(controller, '/api/subscriptions', 'POST');
    expect(req.request.body).toEqual({ strategy_id: 'mom', mode: 'paper', portfolio_id: 'pf_2' });
    req.flush(sub({ strategy_id: 'mom', portfolio_id: 'pf_2' }));
    (await nextRequest(controller, '/api/subscriptions')).flush(page([]));
    await tick();
  });

  it('opens a paper portfolio with the first Paper follow, as Get set up does (U-02, U-13)', async () => {
    const el = await render([sub({ strategy_id: 'other', portfolio_id: null })], []);
    // Paper is the start for someone with no portfolio, with no dead end.
    expect(el.querySelector<HTMLInputElement>('input[value="paper"]')!.checked).toBe(true);
    expect(el.textContent).toContain('Follow opens one for you with 100,000 in pretend money.');
    button(el, 'Follow').click();
    const made = await nextRequest(controller, '/api/portfolios', 'POST');
    expect(made.request.body).toMatchObject({ initial_cash: 100000 });
    made.flush(MAIN);
    (await nextRequest(controller, '/api/portfolios')).flush(page([MAIN]));
    const req = await nextRequest(controller, '/api/subscriptions', 'POST');
    expect(req.request.body).toEqual({ strategy_id: 'mom', mode: 'paper', portfolio_id: 'pf_1' });
    req.flush(sub({ strategy_id: 'mom', portfolio_id: 'pf_1' }));
    (await nextRequest(controller, '/api/subscriptions')).flush(page([]));
    await tick();
  });

  it('shows the same follow control as Today once you follow it (M8)', async () => {
    const el = await render([sub({ strategy_id: 'mom', portfolio_id: 'pf_1' })]);
    // One sentence names the portfolio and the mode (ux-ease flow 5).
    expect(el.querySelector('.lead')!.textContent!.trim()).toBe('You follow it in Main, Paper.');
    expect(el.textContent).toContain('Change mode');
    const control = el.querySelector('app-follow-control')!;
    expect(control.textContent).toContain('In Main');
    expect(control.querySelector<HTMLInputElement>('input[value="paper"]')!.checked).toBe(true);
    const labels = [...control.querySelectorAll('.mode')].map((m) => m.textContent!.trim());
    expect(labels).toEqual(MODES.map((m) => m.label));
    expect(button(el, 'Follow')).toBeUndefined();
  });

  it('says what a follow does while on trial, the same for both modes (U-14)', async () => {
    fixture = TestBed.createComponent(FollowPanel);
    fixture.componentRef.setInput('strategyId', 'mom');
    fixture.componentRef.setInput('status', 'shadow');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/portfolios')).flush(page([MAIN]));
    (await nextRequest(controller, '/api/subscriptions')).flush(page([]));
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain(ON_TRIAL_RULE);
    expect(el.textContent).toContain(
      'Approve each trade and Automatic need a broker portfolio and 20 paper days.',
    );
    pick(el, 'paper');
    expect(el.textContent).toContain(ON_TRIAL_RULE);
  });

  it('reloads what you follow when the strategy is approved (ux-ease flow 5)', async () => {
    fixture = TestBed.createComponent(FollowPanel);
    fixture.componentRef.setInput('strategyId', 'mom');
    fixture.componentRef.setInput('status', 'shadow');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/portfolios')).flush(page([MAIN]));
    (await nextRequest(controller, '/api/subscriptions')).flush(page([]));
    await tick();
    fixture.detectChanges();
    // Approval makes Default follow it on paper: the panel reads the list again.
    fixture.componentRef.setInput('status', 'active');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/subscriptions')).flush(
      page([sub({ strategy_id: 'mom', portfolio_id: 'pf_1', mode: 'paper' })]),
    );
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.lead')!.textContent!.trim()).toBe('You follow it in Main, Paper.');
    expect(button(el, 'Follow')).toBeUndefined();
  });

  it('a follow that already exists reads in plain words, with no id (ux-ease flow 5)', async () => {
    const toasts = TestBed.inject(ToastService);
    const error = vi.spyOn(toasts, 'error');
    const info = vi.spyOn(toasts, 'info');
    const el = await render();
    pick(el, 'paper');
    button(el, 'Follow').click();
    const req = await nextRequest(controller, '/api/subscriptions', 'POST');
    // Quiet: the panel says it in its own words, not the interceptor's "Conflict".
    expect(req.request.headers.has('X-Stonks-Silent')).toBe(false);
    req.flush(
      {
        title: 'Conflict',
        status: 409,
        detail:
          "this portfolio already follows mom (paper, sub_9f2): change that follow's mode instead",
      },
      { status: 409, statusText: 'Conflict' },
    );
    (await nextRequest(controller, '/api/subscriptions')).flush(
      page([sub({ strategy_id: 'mom', portfolio_id: 'pf_1', mode: 'paper' })]),
    );
    await tick();
    fixture.detectChanges();
    expect(error).not.toHaveBeenCalled();
    expect(info).toHaveBeenCalledWith('Main already follows this strategy, on Paper.');
    expect(el.querySelector('.lead')!.textContent!.trim()).toBe('You follow it in Main, Paper.');
    expect(el.textContent).not.toContain('sub_9f2');
  });

  it('locks following without paper.manage', async () => {
    allowed = false;
    const el = await render();
    expect(button(el, 'Follow').disabled).toBe(true);
    expect(el.textContent).toContain('Traders and admins only.');
  });

  // REQ-NOTIF-PREF-2: mute a followed strategy from its page.
  it('mutes the alerts of a followed strategy', async () => {
    const el = await render([sub({ strategy_id: 'mom' })]);
    (await nextRequest(controller, '/api/notifications/preferences')).flush({
      muted_strategies: [],
    });
    await tick();
    fixture.detectChanges();
    const mute = el.querySelector<HTMLInputElement>('[data-testid=strategy-mute]')!;
    expect(mute.checked).toBe(false);
    expect(mute.getAttribute('role')).toBe('switch');
    mute.checked = true;
    mute.dispatchEvent(new Event('change'));
    const req = await nextRequest(controller, '/api/notifications/strategies/mom/mute', 'PUT');
    expect(req.request.body).toEqual({ muted: true });
    req.flush({ muted_strategies: [{ strategy_id: 'mom', until: '9999-12-31T00:00:00Z' }] });
    await tick();
    fixture.detectChanges();
    expect(mute.checked).toBe(true);
  });

  it('shows a follow made on another device within seconds (REQ-QUAL-LIFT-5)', async () => {
    const el = await render([]);
    expect(button(el, 'Follow')).toBeTruthy();
    serverSaysMoved('follows');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/subscriptions')).flush(
      page([sub({ strategy_id: 'mom', mode: 'paper', portfolio_id: 'pf_1' })]),
    );
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.lead')!.textContent).toContain('You follow it in Main, Paper.');
    expect(button(el, 'Follow')).toBeUndefined();
  });

  it('a refresh that fails takes nothing off the panel (REQ-STRAT-STATE-6)', async () => {
    const el = await render([sub({ strategy_id: 'mom', mode: 'paper', portfolio_id: 'pf_1' })]);
    serverSaysMoved('follows');
    fixture.detectChanges();
    (await nextRequest(controller, '/api/subscriptions')).flush(
      {},
      { status: 500, statusText: 'Server Error' },
    );
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('app-refresh-note')).not.toBeNull();
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(el.querySelector('.lead')!.textContent).toContain('You follow it in Main, Paper.');
  });
});
