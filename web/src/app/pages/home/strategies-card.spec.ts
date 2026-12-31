import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { MODES } from '../../shared/governance-labels';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { HomeStore } from './home-store';
import { StrategiesCard } from './strategies-card';
import { figures } from '../../../testing/strategy-fixtures';
import { sub } from '../../../testing/home-fixtures';
import { newerVersion } from '../../../testing/version-fixtures';

describe('StrategiesCard', () => {
  let fixture: ComponentFixture<StrategiesCard>;
  let controller: HttpTestingController;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting(), HomeStore],
    });
    controller = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    await loading;
  });

  afterEach(() => controller.verify());

  /** Opens the follow editor of row `i` (F42): the shared control in a sheet. */
  async function openEditor(el: HTMLElement, i = 0) {
    el.querySelectorAll<HTMLButtonElement>('.row .change')[i].click();
    await tick();
    fixture.detectChanges();
  }

  async function render(list: object | null, status = 200, summaries: object[] = [], open = true) {
    fixture = TestBed.createComponent(StrategiesCard);
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/subscriptions');
    const items = Array.isArray(list) ? list : [];
    if (status === 200) req.flush({ items, total: items.length, limit: 500, offset: 0 });
    else req.flush({ title: 'x', status }, { status, statusText: 'x' });
    await tick();
    fixture.detectChanges();
    if (status === 200 && items.length) {
      (await nextRequest(controller, '/api/shadow/pnl')).flush({
        items: summaries,
        total: summaries.length,
        limit: 500,
        offset: 0,
      });
      await tick();
      fixture.detectChanges();
      if (open) await openEditor(fixture.nativeElement as HTMLElement);
    }
    return fixture.nativeElement as HTMLElement;
  }

  /** The first row's checked follow mode (M8: the shared follow control). */
  function modeValue(el: HTMLElement): string | null {
    return (
      el.querySelector<HTMLInputElement>('app-follow-control input[type="radio"]:checked')?.value ??
      null
    );
  }

  function option(el: HTMLElement, value: string) {
    return el.querySelector<HTMLInputElement>(
      `app-follow-control input[type="radio"][value="${value}"]`,
    )!;
  }

  function pick(el: HTMLElement, value: string) {
    const radio = option(el, value);
    radio.checked = true;
    radio.dispatchEvent(new Event('change'));
  }

  it('points at a newer version, on the page that says what changed (REQ-LEAD-LIB-7)', async () => {
    const el = await render([sub({ newer_version: newerVersion() })], 200, [], false);
    const link = el.querySelector<HTMLAnchorElement>('a.newer')!;
    expect(link.getAttribute('href')).toBe('/strategies/momentum-v3#follow-title');
    expect(link.textContent).toContain('Newer version');
  });

  it('shows each strategy as a read-only row with its mode and Change (F42)', async () => {
    const el = await render([sub({ paper_days_completed: 12 })], 200, [], false);
    const row = el.querySelector('.row')!;
    expect(row.querySelector('.strategy')?.textContent).toContain('momentum-v3');
    expect(row.querySelector('.mode')?.textContent?.trim()).toBe('Paper');
    // No switch or mode radios on the glance page: one Change per row.
    expect(el.querySelector('[role="switch"]')).toBeNull();
    expect(el.querySelector('input[type="radio"]')).toBeNull();
    expect(row.querySelector('.change')?.textContent).toContain('Change how you follow');
    expect(el.querySelector('app-follow-control')).toBeNull();
  });

  it('opens the follow editor on Change, with its switch and mode', async () => {
    const el = await render([sub({ paper_days_completed: 12 })]);
    expect(el.querySelector('#follow-edit-title')?.textContent).toContain('Follow momentum-v3');
    expect(el.querySelector('[role="switch"]')!.getAttribute('aria-checked')).toBe('true');
    expect(modeValue(el)).toBe('paper');
  });

  it('keeps Automatic locked, says the rule once and the count per row (M8, F4)', async () => {
    const el = await render([
      sub({ paper_days_completed: 12 }),
      sub({ id: 'sub_2', strategy_id: 'value_1a2b3c4d', paper_days_completed: 3 }),
    ]);
    expect(option(el, 'auto')).toBeNull();
    const rule = 'More modes unlock after 20 paper days.';
    expect(el.querySelectorAll('.rule').length).toBe(1);
    expect(el.querySelector('.rule')!.textContent).toContain(rule);
    // Paper days are said once, on the portfolio overview, never per row (F41).
    expect(el.querySelector('.list')!.textContent).not.toContain('paper days');
  });

  it('switches notify and paper straight away', async () => {
    const el = await render([sub({ mode: 'notify', paper_days_completed: 0 })]);
    pick(el, 'paper');
    const req = await nextRequest(controller, '/api/subscriptions/sub_1', 'PATCH');
    expect(req.request.body).toEqual({ mode: 'paper' });
    req.flush(sub({ mode: 'paper', paper_days_completed: 0 }));
    await tick();
    fixture.detectChanges();
    expect(modeValue(el)).toBe('paper');
    // The row follows the change.
    expect(el.querySelector('.row .mode')?.textContent?.trim()).toBe('Paper');
    // As before the redesign: the mode's line and how far it has come show on the row.
    const help = el.querySelector('app-follow-control .help')!;
    expect(help.textContent).toContain(MODES[1].help);
    const why = [...el.querySelectorAll('app-follow-control .why')].find((p) =>
      p.textContent?.includes('Your paper days: 0 of 20.'),
    )!;
    expect(why.classList).not.toContain('visually-hidden');
  });

  it('turns a strategy off', async () => {
    const el = await render([sub()]);
    el.querySelector<HTMLButtonElement>('[role="switch"]')!.click();
    const req = await nextRequest(controller, '/api/subscriptions/sub_1', 'PATCH');
    expect(req.request.body).toEqual({ enabled: false });
    req.flush(sub({ enabled: false }));
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('[role="switch"]')!.getAttribute('aria-checked')).toBe('false');
  });

  it('asks for the step-up, a reason and the typed portfolio name before auto', async () => {
    const stepUp = vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(true);
    const confirm = vi
      .spyOn(TestBed.inject(ConfirmService), 'confirmWithReason')
      .mockResolvedValue('ready');
    const el = await render([sub()]);
    pick(el, 'auto');
    const req = await nextRequest(controller, '/api/subscriptions/sub_1', 'PATCH');
    expect(stepUp).toHaveBeenCalled();
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ typedConfirmation: 'Your portfolio', tone: 'danger' }),
    );
    expect(req.request.body).toEqual({
      mode: 'auto',
      reason: 'ready',
      confirm_portfolio_name: 'Your portfolio',
    });
    req.flush(sub({ mode: 'auto' }));
    await tick();
  });

  it('sends nothing and restores the mode when the step-up is cancelled', async () => {
    vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(false);
    const el = await render([sub()]);
    pick(el, 'auto');
    await tick();
    fixture.detectChanges();
    controller.expectNone('/api/subscriptions/sub_1');
    expect(modeValue(el)).toBe('paper');
  });

  it('shows the strategy name as shown, never the id, on the auto ticket', async () => {
    vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(true);
    const confirm = vi
      .spyOn(TestBed.inject(ConfirmService), 'confirmWithReason')
      .mockResolvedValue(null);
    const el = await render([sub({ strategy_id: 'value_1a2b3c4d' })]);
    pick(el, 'auto');
    await tick();
    expect(confirm.mock.calls[0][0].ticket?.lines[0].value).toBe('Value 1a2b');
    controller.expectNone('/api/subscriptions/sub_1');
  });

  it('auto confirm passes ticket.live true (UX-14)', async () => {
    vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(true);
    const confirm = vi
      .spyOn(TestBed.inject(ConfirmService), 'confirmWithReason')
      .mockResolvedValue(null);
    const el = await render([sub()]);
    pick(el, 'auto');
    await tick();
    const options = confirm.mock.calls[0][0];
    expect(options.ticket?.live).toBe(true);
    // ACCT-UX-5: the ticket also names the broker and lists each gate check.
    expect(options.ticket?.lines.map((l) => l.label)).toEqual([
      'Strategy',
      'Author',
      'Portfolio',
      'Broker',
      'Follow',
      'Paper days',
      'Broker portfolio',
    ]);
    expect(options.ticket?.lines[4].value).toBe('Automatic');
    controller.expectNone('/api/subscriptions/sub_1');
  });

  it('keeps approve each trade locked with auto until the gate passes (19.8)', async () => {
    const el = await render([sub({ paper_days_completed: 12 })]);
    expect(option(el, 'approve')).toBeNull();
    const why = el.querySelector('fieldset.modes')!.getAttribute('aria-describedby')!;
    expect(el.querySelector(`[id="${why}"]`)!.textContent).toContain(
      'More modes unlock after 20 paper days.',
    );
  });

  it('turns on approve each trade after a step-up, a ticket and the typed name', async () => {
    const stepUp = vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(true);
    const confirm = vi
      .spyOn(TestBed.inject(ConfirmService), 'confirmWithReason')
      .mockResolvedValue('ready');
    const el = await render([sub()]);
    pick(el, 'approve');
    const req = await nextRequest(controller, '/api/subscriptions/sub_1', 'PATCH');
    expect(stepUp).toHaveBeenCalled();
    const options = confirm.mock.calls[0][0];
    expect(options.typedConfirmation).toBe('Your portfolio');
    expect(options.ticket?.live).toBe(true);
    expect(options.ticket?.lines[4].value).toBe('Approve each trade');
    expect(req.request.body).toEqual({
      mode: 'approve',
      reason: 'ready',
      confirm_portfolio_name: 'Your portfolio',
    });
    req.flush(sub({ mode: 'approve' }));
    await tick();
    fixture.detectChanges();
    expect(modeValue(el)).toBe('approve');
  });

  it('from approve, auto is open once the gate passed', async () => {
    const el = await render([sub({ mode: 'approve' })]);
    expect(option(el, 'auto').disabled).toBe(false);
  });

  it('re-enabling an auto subscription asks for step-up and confirm, cancel sends no PATCH (UX-02)', async () => {
    const stepUp = vi.spyOn(TestBed.inject(StepUpService), 'ensure').mockResolvedValue(true);
    const confirm = vi
      .spyOn(TestBed.inject(ConfirmService), 'confirmWithReason')
      .mockResolvedValue(null);
    const el = await render([sub({ mode: 'auto', enabled: false })]);
    const toggle = el.querySelector<HTMLButtonElement>('[role="switch"]')!;
    toggle.click();
    await tick();
    fixture.detectChanges();
    expect(stepUp).toHaveBeenCalled();
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ ticket: expect.objectContaining({ live: true }) }),
    );
    controller.expectNone('/api/subscriptions/sub_1');
    expect(toggle.disabled).toBe(false);
    expect(toggle.getAttribute('aria-checked')).toBe('false');

    confirm.mockResolvedValue('back from holiday');
    toggle.click();
    const req = await nextRequest(controller, '/api/subscriptions/sub_1', 'PATCH');
    expect(req.request.body).toEqual({
      enabled: true,
      reason: 'back from holiday',
      confirm_portfolio_name: 'Your portfolio',
    });
    req.flush(sub({ mode: 'auto', enabled: true }));
    await tick();
  });

  it('turning a paused auto subscription off needs no step-up', async () => {
    const stepUp = vi.spyOn(TestBed.inject(StepUpService), 'ensure');
    const el = await render([sub({ mode: 'auto', enabled: true })]);
    el.querySelector<HTMLButtonElement>('[role="switch"]')!.click();
    const req = await nextRequest(controller, '/api/subscriptions/sub_1', 'PATCH');
    expect(stepUp).not.toHaveBeenCalled();
    req.flush(sub({ mode: 'auto', enabled: false }));
    await tick();
  });

  it('copes with a cancelled server step-up: no stuck busy state, no success toast', async () => {
    const prompt = vi.spyOn(TestBed.inject(StepUpService), 'prompt').mockResolvedValue(false);
    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    const el = await render([sub()]);
    const toggle = el.querySelector<HTMLButtonElement>('[role="switch"]')!;
    toggle.click();
    (await nextRequest(controller, '/api/subscriptions/sub_1', 'PATCH')).flush(
      { title: 'Step-up needed', status: 403, code: 'step_up_required' },
      { status: 403, statusText: 'Forbidden' },
    );
    await tick(5);
    fixture.detectChanges();
    expect(prompt).toHaveBeenCalled();
    expect(success).not.toHaveBeenCalled();
    expect(toggle.disabled).toBe(false);
    expect(toggle.getAttribute('aria-checked')).toBe('true');
  });

  it('edits one strategy at a time, and Done closes the editor', async () => {
    const el = await render(
      [sub(), sub({ id: 'sub_2', strategy_id: 'value_1a2b3c4d', mode: 'notify' })],
      200,
      [],
      false,
    );
    await openEditor(el, 1);
    expect(el.querySelector('#follow-edit-title')?.textContent).toContain('Value 1a2b');
    expect(el.querySelectorAll('app-follow-control')).toHaveLength(1);
    expect(modeValue(el)).toBe('notify');
    [...el.querySelectorAll<HTMLButtonElement>('button')]
      .find((b) => b.textContent?.includes('Done'))!
      .click();
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('app-follow-control')).toBeNull();
  });

  it('names strategies and modes in trader words (UX-27, UX-31)', async () => {
    const el = await render([sub({ strategy_id: 'value_1a2b3c4d', strategy_status: 'shadow' })]);
    expect(el.querySelector('.row .strategy')!.textContent!.trim()).toBe('Value 1a2b');
    expect(el.textContent).toContain('On trial');
    expect(el.textContent).not.toMatch(/shadow/i);
    const labels = [...el.querySelectorAll('app-follow-control .mode')].map((m) =>
      m.textContent!.trim(),
    );
    expect(labels).toEqual(MODES.map((m) => m.label));
    expect(labels).toEqual(['Alerts only', 'Paper', 'Approve each trade', 'Automatic']);
  });

  it('offers a viewer nothing to follow (flow 1)', async () => {
    TestBed.inject(SessionService)['meSignal'].set({ ...TRADER, role: 'viewer', scopes: ['read'] });
    const el = await render([]);
    expect(el.textContent).not.toContain('Follow a strategy');
    expect(el.querySelector('a')?.textContent?.trim()).toBe('See strategies');
  });

  it('lets a self-service viewer follow on paper (open sign-up)', async () => {
    TestBed.inject(SessionService)['meSignal'].set({
      ...TRADER,
      role: 'viewer',
      scopes: ['read', 'paper'],
    });
    const el = await render([]);
    expect(el.textContent).toContain('You follow no strategies yet');
    expect(el.textContent).not.toContain('you do not follow one');
  });

  it('shows a loading state until the follows arrive (REQ-ACCT-UX-11)', async () => {
    fixture = TestBed.createComponent(StrategiesCard);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const req = await nextRequest(controller, '/api/subscriptions');
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    req.flush({ items: [], total: 0, limit: 500, offset: 0 });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('app-loading-state')).toBeNull();
    expect(el.querySelector('app-empty-state')).not.toBeNull();
  });

  it('offers a retry when the list cannot load', async () => {
    const el = await render(null, 500);
    expect(el.textContent).toContain('Could not load your strategies');
    expect(el.textContent).not.toContain('Coming soon');
    el.querySelector<HTMLButtonElement>('app-error-state button')!.click();
    fixture.detectChanges();
    (await nextRequest(controller, '/api/subscriptions')).flush({
      items: [],
      total: 0,
      limit: 500,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('You follow no strategies yet');
  });

  it('says how to start when the trader follows nothing', async () => {
    const el = await render([]);
    expect(el.textContent).toContain('You follow no strategies yet');
    const follow = [...el.querySelectorAll('a')].filter((a) =>
      a.textContent?.includes('Follow a strategy'),
    );
    expect(follow.length).toBe(2);
    expect(follow[1].getAttribute('href')).toBe('/strategies');
  });

  it('shows a viewer why the switches are off', async () => {
    const session = TestBed.inject(SessionService);
    const loading = session.load(true);
    (await nextRequest(controller, '/api/auth/me')).flush({
      ...TRADER,
      role: 'viewer',
      scopes: ['read'],
    });
    await loading;
    const el = await render([sub()]);
    expect(el.querySelector<HTMLButtonElement>('[role="switch"]')!.disabled).toBe(true);
    expect(el.querySelector<HTMLFieldSetElement>('app-follow-control fieldset')!.disabled).toBe(
      true,
    );
    expect(el.textContent).toContain('Traders and admins only.');
  });

  it("shows each strategy's paper return and its last 30 days as a line", async () => {
    fixture = TestBed.createComponent(StrategiesCard);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/subscriptions')).flush({
      items: [sub()],
      total: 1,
      limit: 500,
      offset: 0,
    });
    await tick();
    fixture.detectChanges();
    (await nextRequest(controller, '/api/shadow/pnl')).flush({
      items: [
        {
          strategy_id: 'momentum-v3',
          cumulative_return: 0.0521,
          days: 14,
          first_day: '2026-09-01',
          latest_day: '2026-09-25',
          max_drawdown: -0.01,
          status: 'active',
          total_value: 10_521,
          figures: figures({ first_day: '2026-09-01' }),
        },
      ],
      total: 1,
      limit: 500,
      offset: 0,
    });
    const rows = [10_000, 10_200, 10_521].map((total_value, i) => ({
      day: `2026-09-2${i}`,
      total_value,
      daily_change: null,
      daily_return: null,
      cumulative_return: null,
      drawdown: 0,
    }));
    (await nextRequest(controller, '/api/shadow/strategies/momentum-v3/pnl')).flush({
      strategy_id: 'momentum-v3',
      rows,
    });
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('.ret')?.textContent).toContain('+5.21%');
    expect(el.querySelector('.ret .num')?.classList).toContain('gain');
    // Where it was earned and when, in sight (REQ-UX-DATA-5).
    expect(el.querySelector('.ret')?.textContent).toMatch(/Paper, .* to .*2026/);
    // The return says it is simulated (REQ-QUAL-COMP-2).
    expect(el.querySelector('app-disclaimer')?.textContent).toContain('simulated');
    expect(el.querySelector('app-sparkline path.line')).not.toBeNull();
    expect(el.querySelector('h2')?.textContent).toContain('Strategies I follow');
  });
});
