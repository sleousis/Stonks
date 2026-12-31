import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { Draft } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { LIFECYCLE } from '../../shared/governance-labels';
import { nextRequest, page, tick } from '../../../testing/http';
import {
  answerDialog,
  dialogForm,
  goLiveReport,
  isHoldDialog,
} from '../../../testing/status-dialog';
import { flowSummary } from '../../../testing/flow-fixtures';
import { makeDraft } from '../../../testing/studio-fixtures';
import { DraftShip } from './draft-ship';

/** What a trader may do here: put on trial and approve alone (S10). */
const TRADER = new Set(['strategy.trial', 'strategy.go_live']);

describe('DraftShip', () => {
  let fixture: ComponentFixture<DraftShip>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.fn>;
  let emitted: Draft[];

  /** `allowed`: true for an admin, false for a viewer, 'trader' for a trader. */
  function setup(draft: Draft, answer = true, allowed: boolean | 'trader' = true): void {
    confirm = vi.fn().mockResolvedValue(answer);
    TestBed.configureTestingModule({
      imports: [DraftShip],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: ConfirmService, useValue: { confirm } },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    const can = (p: string) => (allowed === 'trader' ? TRADER.has(p) : allowed);
    vi.spyOn(session, 'can').mockImplementation((p) => can(p));
    vi.spyOn(session, 'whyNot').mockImplementation((p) =>
      can(p) ? null : 'Traders and admins only.',
    );
    fixture = TestBed.createComponent(DraftShip);
    fixture.componentRef.setInput('draft', draft);
    emitted = [];
    fixture.componentInstance.changed.subscribe((d) => emitted.push(d));
    fixture.detectChanges();
    el = fixture.nativeElement;
  }

  const TRIAL_CHECK = '/api/studio/drafts/draft_abc123/trial-check';
  const JOBS = '/api/studio/drafts/draft_abc123/jobs';

  afterEach(() => {
    controller.match((r) => r.url === TRIAL_CHECK || r.url === JOBS);
    controller.verify();
  });

  const registered = (status: 'shadow' | 'active') =>
    makeDraft({
      status: 'registered',
      registered_strategy_id: 'studio_rsi_dip_buyer',
      strategy_status: status,
    });

  function buttonNamed(text: string): HTMLButtonElement {
    const b = [...el.querySelectorAll('button')].find((x) => x.textContent?.includes(text));
    if (!b) throw new Error(`no button ${text}`);
    return b;
  }

  it('puts it on trial only after the trader confirms', async () => {
    setup(makeDraft());
    expect(el.textContent).toContain('Draft');

    buttonNamed(LIFECYCLE.paper.label).click();
    await tick();
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        title: 'Put RSI dip buyer on trial?',
        confirmLabel: LIFECYCLE.paper.label,
        // REQ-STRAT-STUDIO-13 and REQ-STRAT-SEC-6: who will see it, what approval needs.
        points: [
          expect.stringContaining('Everyone on this install will see'),
          expect.stringMatching(/lab run with the Full tests.*robustness reports.*override/),
        ],
      }),
    );

    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/register', 'POST');
    req.flush(registered('shadow'));
    await tick();
    expect(emitted.at(-1)?.strategy_status).toBe('shadow');
  });

  it('reads what the newest test found, which its list leaves out (U-18)', async () => {
    setup(makeDraft());
    const job = {
      id: 'job_q',
      kind: 'backtest',
      status: 'succeeded',
      progress: 1,
      params: {},
      created_at: '2026-12-31T06:00:00Z',
      finished_at: '2026-12-31T06:01:00Z',
      result: null,
    };
    (await nextRequest(controller, JOBS)).flush({
      backtest: { job, request: {}, rules_changed: false, quick: { names: 4, own: [], years: 5 } },
      lab_run: null,
    });
    const summary = flowSummary();
    (await nextRequest(controller, '/api/jobs/job_q')).flush({
      ...job,
      result: {
        summary: {
          ...summary,
          verdict: { ...summary.verdict, code: 'too_few' },
          next: { ...summary.next, code: 'longer' },
        },
      },
    });
    await tick(2);
    fixture.detectChanges();
    const stand = el.querySelector('.stand')!;
    expect(stand.textContent).toContain('Too few trades to judge.');
    expect(stand.textContent).toContain('Quick test');
    expect(buttonNamed(LIFECYCLE.paper.label).classList).not.toContain('btn-primary');
  });

  it('carries the test verdict and what to do first, before the button (U-18)', async () => {
    setup(makeDraft());
    const went: string[] = [];
    fixture.componentInstance.goTo.subscribe((tab) => went.push(tab));
    (await nextRequest(controller, JOBS)).flush({ backtest: null, lab_run: null });
    await tick(2);
    fixture.detectChanges();
    const stand = el.querySelector('.stand')!;
    expect(stand.textContent).toContain('It has not been tested yet.');
    expect(stand.textContent).toContain('Run a test first.');
    // The test is the main button. The trial stays there, and stays allowed.
    expect(buttonNamed(LIFECYCLE.paper.label).classList).not.toContain('btn-primary');
    expect(buttonNamed(LIFECYCLE.paper.label).disabled).toBe(false);
    buttonNamed('Test it first').click();
    expect(went).toEqual(['test']);
    buttonNamed(LIFECYCLE.paper.label).click();
    await tick();
    expect(confirm.mock.calls[0][0].points[0]).toBe('It has not been tested yet.');
    (await nextRequest(controller, '/api/studio/drafts/draft_abc123/register', 'POST')).flush(
      registered('shadow'),
    );
    await tick();
  });

  it('lists what everyone will see and opens a private list only after a yes (REQ-FLOW-SHARE-3, REQ-FLOW-SAFE-4)', async () => {
    setup(makeDraft());
    (await nextRequest(controller, TRIAL_CHECK)).flush({
      n_names: 1,
      n_untraded: 0,
      untraded: [],
      n_traded_daily: 1,
      own_list: 'mine',
      notes: 'my own thoughts',
      hypothesis: 'Panic sellers pay',
      private_lists: [{ id: 'mine', name: 'My picks', n_names: 43, yours: true }],
    });
    await tick(2);
    fixture.detectChanges();
    const along = el.querySelector('.along')!;
    for (const part of ['my own thoughts', 'Panic sellers pay', 'My picks', '43'])
      expect(along.textContent).toContain(part);
    expect(buttonNamed(LIFECYCLE.paper.label).disabled).toBe(true);
    along.querySelector<HTMLInputElement>('input')!.click();
    fixture.detectChanges();
    buttonNamed(LIFECYCLE.paper.label).click();
    await tick();
    expect(confirm.mock.calls[0][0].points.join(' ')).toContain('My picks');
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/register', 'POST');
    expect(req.request.body).toEqual({ open_lists: ['mine'] });
    req.flush(registered('shadow'));
    await tick();
  });

  it('refuses a list that is private to somebody else', async () => {
    setup(makeDraft());
    (await nextRequest(controller, TRIAL_CHECK)).flush({
      n_names: 0,
      n_untraded: 0,
      untraded: [],
      n_traded_daily: 0,
      private_lists: [{ id: 'x', name: 'Theirs', n_names: 0, yours: false }],
    });
    await tick(2);
    fixture.detectChanges();
    expect(buttonNamed(LIFECYCLE.paper.label).disabled).toBe(true);
    expect(el.querySelector('.along input')).toBeNull();
    expect(el.textContent).toContain('private to someone else');
  });

  it('says a code draft takes no robustness reports to its trial', async () => {
    setup(makeDraft({ kind: 'code' }), false);
    buttonNamed(LIFECYCLE.paper.label).click();
    await tick();
    const said = confirm.mock.calls[0][0].points.join(' ');
    expect(said).toMatch(/starts without robustness reports.*override/);
    expect(said).not.toContain('newest lab run');
  });

  it('lists what is off, its own list and the pace before the trial (REQ-FLOW-WIRE-6, REQ-FLOW-TEST-6)', async () => {
    setup(makeDraft(), false);
    (await nextRequest(controller, TRIAL_CHECK)).flush({
      n_names: 2,
      n_untraded: 0,
      untraded: [],
      n_traded_daily: 2,
      own_list: 'mine',
      off: [{ en: 'Market is calm', el: '' }],
      slower: { en: 'The daily trading run decides once a day.', el: '' },
    });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('over the members of mine');
    expect(el.querySelector('.off-steps')?.textContent).toContain('Market is calm');
    expect(el.querySelector('.slower')?.textContent).toContain('Use the daily version in Build');
    buttonNamed(LIFECYCLE.paper.label).click();
    await tick();
    const said = confirm.mock.calls[0][0].points.join(' ');
    expect(said).toContain('This step is off, so it will not act: Market is calm.');
    expect(said).toContain('once a day');
  });

  it('names the stocks the daily run does not trade before the trial (REQ-FLOW-TEST-10)', async () => {
    setup(makeDraft());
    (await nextRequest(controller, TRIAL_CHECK)).flush({
      n_names: 8,
      n_untraded: 7,
      untraded: ['A.US', 'B.US', 'C.US', 'D.US', 'E.US'],
      n_traded_daily: 40,
    });
    await tick();
    fixture.detectChanges();
    const text = 'some of its stocks (7 of 8): A.US, B.US, C.US, D.US, E.US and 2 more.';
    expect(el.querySelector('.untraded')?.textContent).toContain(text);
    buttonNamed(LIFECYCLE.paper.label).click();
    await tick();
    expect(confirm.mock.calls[0][0].points[0]).toContain(text);
    (await nextRequest(controller, '/api/studio/drafts/draft_abc123/register', 'POST')).flush(
      registered('shadow'),
    );
    await tick();
  });

  it('says nothing when the daily run trades all of them, and asks only once shown', async () => {
    setup(makeDraft());
    (await nextRequest(controller, TRIAL_CHECK)).flush({
      n_names: 2,
      n_untraded: 0,
      untraded: [],
      n_traded_daily: 40,
    });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.untraded')).toBeNull();
    fixture.componentRef.setInput('shown', false);
    fixture.componentRef.setInput('draft', makeDraft({ updated_at: '2026-09-26T10:00:00Z' }));
    fixture.detectChanges();
    await tick(5);
    controller.expectNone(TRIAL_CHECK);
  });

  it('on trial it says when the next run is, where signals show and how to get alerts (REQ-FLOW-TEST-9)', () => {
    setup(registered('shadow'));
    const lines = [...el.querySelectorAll('.after li')].map((n) => n.textContent ?? '');
    expect(lines).toHaveLength(3);
    expect(lines[0]).toContain('No trading run is scheduled yet.');
    expect(lines[1]).toContain('under Results');
    expect(lines[2]).toContain('Alerts only');
    const links = [...el.querySelectorAll('.after a')].map((a) => a.getAttribute('href'));
    expect(links).toEqual([
      '/strategies/studio_rsi_dip_buyer?tab=results',
      '/strategies/studio_rsi_dip_buyer#follow-title',
    ]);
  });

  it('does nothing when the register confirmation is cancelled', async () => {
    setup(makeDraft(), false);
    buttonNamed(LIFECYCLE.paper.label).click();
    await tick(10);
    expect(confirm).toHaveBeenCalled();
    expect(emitted).toEqual([]);
  });

  it('saves pending edits before registering', async () => {
    setup(makeDraft());
    const ensureSaved = vi.fn().mockResolvedValue(false);
    fixture.componentRef.setInput('ensureSaved', ensureSaved);
    buttonNamed(LIFECYCLE.paper.label).click();
    await tick(10);
    expect(ensureSaved).toHaveBeenCalled();
    // Saving failed, so no register request went out (verify() checks it).
  });

  it('approves with a reason and a hold after the approval check', async () => {
    setup(registered('shadow'));
    expect(el.querySelector('[role="switch"]')).toBeNull();

    buttonNamed(LIFECYCLE.live.label).click();
    (await nextRequest(controller, '/api/strategies/studio_rsi_dip_buyer/golive')).flush(
      goLiveReport('studio_rsi_dip_buyer', true),
    );
    // The approval ticket reads the broker and who follows it, like the strategy page.
    (await nextRequest(controller, '/api/brokers')).flush({
      kind: 'simulated',
      paper: true,
      allow_live: false,
      credentials_configured: false,
      real_money_books: 0,
      trades_real_money: false,
    });
    (await nextRequest(controller, '/api/subscriptions')).flush(page([]));
    await tick(5);
    fixture.detectChanges();
    expect(dialogForm(el)?.textContent).toMatch(/(Go-live|Approval) check passed/);
    expect(el.querySelector('app-mode-stamp')?.textContent).toContain('PAPER');
    expect(isHoldDialog(el)).toBe(true);
    answerDialog(fixture, { reason: 'Shadow run looked right' });

    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/enable', 'POST');
    expect(req.request.body).toEqual({ reason: 'Shadow run looked right', override: false });
    req.flush(registered('active'));
    await tick();
    expect(emitted.at(-1)?.strategy_status).toBe('active');

    fixture.componentRef.setInput('draft', emitted.at(-1));
    fixture.detectChanges();
    expect(buttonNamed(LIFECYCLE.pause.label)).toBeDefined();
    expect(el.textContent).toContain('approved');
    expect(el.textContent).not.toMatch(/(?<!go-)\blive\b/i);
  });

  it('puts an approved strategy back on trial with a reason, never red', async () => {
    setup(registered('active'));
    buttonNamed(LIFECYCLE.pause.label).click();
    await tick();
    fixture.detectChanges();
    expect(dialogForm(el)?.querySelector('button.btn-danger')).toBeNull();
    expect(dialogForm(el)?.querySelector('button[type="submit"]')?.textContent).toContain(
      LIFECYCLE.pause.label,
    );
    answerDialog(fixture, { reason: 'Spread widened' });
    const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/disable', 'POST');
    expect(req.request.body).toEqual({ reason: 'Spread widened', override: false });
    req.flush(registered('shadow'));
    await tick();
    expect(emitted.at(-1)?.strategy_status).toBe('shadow');
  });

  it('does not offer to approve a retired strategy', () => {
    setup(
      makeDraft({
        status: 'registered',
        registered_strategy_id: 'old',
        strategy_status: 'retired',
      }),
    );
    expect([...el.querySelectorAll('button')].map((b) => b.textContent?.trim())).not.toContain(
      LIFECYCLE.live.label,
    );
    expect(el.textContent).toContain('retired');
  });

  describe('permissions (UI-06)', () => {
    it('disables Put on trial with a reason without strategy.trial', async () => {
      setup(makeDraft(), true, false);
      const button = buttonNamed(LIFECYCLE.paper.label);
      expect(button.disabled).toBe(true);
      expect(el.querySelector('app-permission-note')?.textContent).toContain('Traders and admins');
      button.click();
      await tick(5);
      expect(confirm).not.toHaveBeenCalled();
    });

    it('lets a trader put their own draft on trial (NB-02)', async () => {
      setup(makeDraft(), true, 'trader');
      const button = buttonNamed(LIFECYCLE.paper.label);
      expect(button.disabled).toBe(false);
      button.click();
      await tick();
      const req = await nextRequest(controller, '/api/studio/drafts/draft_abc123/register', 'POST');
      req.flush(registered('shadow'));
      await tick();
      expect(emitted).toHaveLength(1);
    });

    it('lets a trader approve their own draft, with no admin (S10)', () => {
      setup(registered('shadow'), true, 'trader');
      expect(buttonNamed(LIFECYCLE.live.label).disabled).toBe(false);
      expect(el.textContent).not.toContain('A trader approves it');
    });

    it('shows a viewer who approves instead of Approve', () => {
      setup(registered('shadow'), true, false);
      const labels = [...el.querySelectorAll('button')].map((b) => b.textContent?.trim());
      expect(labels).not.toContain(LIFECYCLE.live.label);
      expect(el.textContent).toContain('A trader approves it after the approval check.');
      expect(el.textContent).toContain('Follow it');
    });

    it('shows no note for admins', () => {
      setup(registered('active'));
      expect(buttonNamed(LIFECYCLE.pause.label).disabled).toBe(false);
      expect(el.querySelector('app-permission-note')?.textContent ?? '').toBe('');
    });
  });
});
