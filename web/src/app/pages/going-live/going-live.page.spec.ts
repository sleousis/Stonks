import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, input, output } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { serverSaysMoved } from '../../../testing/console-events';
import { nextRequest, page, tick } from '../../../testing/http';
import { PATH_KEYS, pathView, walkedPath } from '../../../testing/path-fixtures';
import { book } from '../../../testing/portfolio-fixtures';
import { STAGES } from '../../shared/live-stages';
import { RiskLimitsPanel } from '../../shared/ui/risk-limits-panel';
import { GoingLivePage } from './going-live.page';
import { LiveRecordCard } from './live-record-card';
import { LiveSettings, type SettingsChange } from './live-settings';
import { rememberPreview } from './preview-memory';
import { SealedRecordsCard } from './sealed-records-card';

/** The sealed records, stubbed: they have their own spec. */
@Component({ selector: 'app-sealed-records-card', template: 'sealed of {{ portfolioId() }}' })
class StubSealed {
  readonly portfolioId = input.required<string>();
}

/** The real-money settings, stubbed: they have their own spec. */
@Component({ selector: 'app-live-settings', template: 'settings of {{ id() }}' })
class StubSettings {
  readonly id = input.required<string>();
  readonly changed = output<SettingsChange>();
}

/** The real-money record, stubbed: the live-record-card spec covers it. */
@Component({ selector: 'app-live-record-card', template: 'record of {{ portfolioId() }}' })
class StubRecord {
  readonly portfolioId = input.required<string>();
}

/** Your own limits, stubbed: the my-limits spec covers the panel. */
@Component({ selector: 'app-risk-limits-panel', template: 'my limits' })
class StubLimits {}

const BROKER = book({
  id: 'pf_b',
  name: 'Sam at IBKR',
  kind: 'broker',
  trading: 'live',
  is_default: true,
});
const PAPER = book({ id: 'pf_p', name: 'Paper' });

describe('GoingLivePage', () => {
  let fixture: ComponentFixture<GoingLivePage>;
  let http: HttpTestingController;

  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([{ path: '**', children: [] }]),
        ...provideApi(),
        provideHttpClientTesting(),
      ],
    });
    TestBed.overrideComponent(GoingLivePage, {
      remove: { imports: [LiveSettings, RiskLimitsPanel, LiveRecordCard, SealedRecordsCard] },
      add: { imports: [StubSettings, StubLimits, StubRecord, StubSealed] },
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush({ ...TRADER, via: 'session' });
    await loading;
  });

  afterEach(() => {
    http.verify();
    localStorage.clear();
  });

  async function settle() {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  async function render(opts: { portfolio?: string; realMoney?: boolean } = {}) {
    fixture = TestBed.createComponent(GoingLivePage);
    if (opts.portfolio) fixture.componentRef.setInput('portfolio', opts.portfolio);
    fixture.detectChanges();
    (await nextRequest(http, '/api/portfolios')).flush(page([BROKER, PAPER]));
    (await nextRequest(http, '/api/brokers/gateways')).flush({ configured: false, gateways: [] });
    (await nextRequest(http, '/api/connections/providers')).flush([]);
    (await nextRequest(http, '/api/connections')).flush(page([]));
    (await nextRequest(http, '/api/subscriptions')).flush(page([]));
    await settle();
    return fixture.nativeElement as HTMLElement;
  }

  async function answerPath(id: string, view = pathView()) {
    (await nextRequest(http, `/api/portfolios/${id}/live/path`)).flush(view);
    await settle();
  }

  async function answerBroker(realMoney = false, path = STAGES, stage = 'broker_paper') {
    await answerPath('pf_b', realMoney ? walkedPath() : pathView());
    (await nextRequest(http, '/api/portfolios/pf_b/live/stage')).flush({
      portfolio_id: 'pf_b',
      stage: realMoney ? 'live_small' : stage,
      path,
      next_stage: realMoney ? 'live_scale' : 'live_small',
      real_money: realMoney,
      history: [],
      days: [],
    });
    (await nextRequest(http, '/api/portfolios/pf_b/live/gate-report')).flush({
      portfolio_id: 'pf_b',
      from_stage: 'broker_paper',
      target: 'live_small',
      passed: false,
      checks: [],
      metrics: {},
      computed_at: '2026-09-27T20:00:00Z',
    });
    (await nextRequest(http, '/api/portfolios/pf_b/live/allocation')).flush({
      portfolio_id: 'pf_b',
      amount: 1000,
      currency: 'USD',
      reason: 'start',
      updated_at: '2026-09-27T10:00:00Z',
      updated_by: 'user:u',
    });
    (await nextRequest(http, '/api/portfolios/pf_b/live/account-profile')).flush(
      { detail: 'none' },
      { status: 404, statusText: 'Not Found' },
    );
    (await nextRequest(http, '/api/portfolios/pf_b/live/rules')).flush({
      portfolio_id: 'pf_b',
      safeguards: [{ name: 'capital_ramp', on: true, settings: {} }],
      account_rules_on: false,
      profile_set: false,
      account_rules: [],
    });
    await settle();
  }

  it('walks Practice in place of Broker paper at an exchange with none (REQ-LEAD-COIN-18)', async () => {
    const el = await render();
    await answerBroker(
      false,
      ['sim_paper', 'gateway_readonly', 'exchange_practice', 'live_small', 'live_scale'],
      'exchange_practice',
    );
    const labels = [...el.querySelectorAll('.stages .stage-label')].map((s) => s.textContent);
    expect(labels.map((l) => l?.trim())).toEqual([
      'Simulated',
      'Broker read-only',
      'Practice',
      'Real money, small',
      'Real money, full',
    ]);
    expect(el.querySelector('.stages [aria-current="step"]')!.textContent).toContain('Practice');
  });

  it('says so when a step cannot be checked, and checks again on Try again', async () => {
    const el = await render();
    await answerPath('pf_b');
    (await nextRequest(http, '/api/portfolios/pf_b/live/stage')).flush(
      { title: 'Server error', status: 500, detail: 'state is busy' },
      { status: 500, statusText: 'Server Error' },
    );
    (await nextRequest(http, '/api/portfolios/pf_b/live/gate-report')).flush({
      portfolio_id: 'pf_b',
      from_stage: 'broker_paper',
      target: 'live_small',
      passed: false,
      checks: [],
      metrics: {},
      computed_at: '2026-09-27T20:00:00Z',
    });
    (await nextRequest(http, '/api/portfolios/pf_b/live/allocation')).flush({
      portfolio_id: 'pf_b',
      amount: 1000,
      currency: 'USD',
      reason: 'start',
      updated_at: '2026-09-27T10:00:00Z',
      updated_by: 'user:u',
    });
    (await nextRequest(http, '/api/portfolios/pf_b/live/account-profile')).flush(
      { detail: 'none' },
      { status: 404, statusText: 'Not Found' },
    );
    (await nextRequest(http, '/api/portfolios/pf_b/live/rules')).flush({
      portfolio_id: 'pf_b',
      safeguards: [],
      account_rules_on: false,
      profile_set: false,
      account_rules: [],
    });
    await settle();
    const alert = el.querySelector('app-error-state');
    expect(alert?.textContent).toContain('State is busy. Try again.');
    const retry = [...alert!.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('Try again'),
    )!;
    retry.click();
    await nextRequest(http, '/api/portfolios/pf_b/live/stage');
  });

  const keys = (el: HTMLElement, list: string) =>
    [...el.querySelectorAll(`${list} li.step`)].map((s) => s.getAttribute('data-step'));

  it('shows one list with one count and one next step, the done ones folded (U-15)', async () => {
    rememberPreview('pf_b', '2026-09-27T10:00:00Z');
    const el = await render();
    await answerBroker();
    expect(el.querySelector('app-error-state')).toBeNull();
    expect(keys(el, '.done-steps')).toEqual([
      'paper_days',
      'recent_replay',
      'go_live',
      'account_checks',
      'stage_gateway_readonly',
      'stage_broker_paper',
      'allocation',
      'safeguards',
      'preview',
    ]);
    expect(el.querySelector<HTMLDetailsElement>('.done-steps')!.open).toBe(false);
    expect(el.querySelector('.done-steps summary')!.textContent).toContain('9 steps done');
    expect(keys(el, '.open-steps')).toEqual([
      'broker',
      'broker_paper_sessions',
      'kill_switch_drill',
      'rehearsals',
      'profile',
      'stage_live_small',
      'mode',
    ]);
    const state = (key: string) =>
      el.querySelector(`li[data-step="${key}"] .state`)!.textContent!.trim();
    expect(state('broker')).toBe('Waiting for your admin');
    expect(state('allocation')).toBe('Done');
    expect(state('profile')).toBe('Not yet');
    // One count, in the head, the bar and the standfirst.
    expect(el.querySelector('.progress')!.textContent).toContain('9 of 16');
    const bar = el.querySelector('[role="progressbar"][aria-label="Steps done"]')!;
    expect(bar.getAttribute('aria-valuemax')).toBe('16');
    expect(bar.getAttribute('aria-valuenow')).toBe('9');
    expect(el.querySelector('app-page-header')!.textContent).toContain(
      'Sam at IBKR is at Broker paper. 9 of 16 steps done.',
    );
    // One next step: the first that is yours, with the one primary button.
    const next = [...el.querySelectorAll('li[aria-current="step"].step')];
    expect(next.map((li) => li.getAttribute('data-step'))).toEqual(['broker_paper_sessions']);
    expect(state('broker_paper_sessions')).toBe('Next step');
    expect(el.querySelectorAll('.steps .btn-primary')).toHaveLength(1);
    // A step keeps its place in the whole list.
    expect(next[0].textContent).toContain('Step 8:');
    const profileLink = el.querySelector<HTMLAnchorElement>('li[data-step="profile"] a')!;
    // The settings are sections of this page now (F3).
    expect(profileLink.getAttribute('href')).toBe('/going-live?portfolio=pf_b#account-profile');
    expect(el.querySelector('app-live-settings')!.textContent).toContain('settings of pf_b');
    expect(el.querySelector('#limits app-risk-limits-panel')).not.toBeNull();
    // No real money yet: a PAPER stamp and no brass.
    expect(el.querySelector('app-page-header app-mode-stamp')!.textContent).toContain('PAPER');
    expect(el.querySelector('ol.open-steps')!.classList).not.toContain('live');
  });

  it('goes to the section a link names once the steps above it are there', async () => {
    const went: string[] = [];
    const scroll = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function (this: Element) {
      went.push(this.id);
    };
    try {
      await TestBed.inject(Router).navigate(['/going-live'], { fragment: 'limits' });
      const el = await render();
      expect(went).toEqual([]);
      await answerBroker();
      expect(el.querySelector<HTMLDetailsElement>('#limits-fold')!.open).toBe(true);
      expect(went).toEqual(['limits']);
    } finally {
      Element.prototype.scrollIntoView = scroll;
    }
  });

  it('opens the fold a step leads into', async () => {
    const el = await render();
    await answerBroker();
    const fold = el.querySelector<HTMLDetailsElement>('#settings-fold')!;
    expect(fold.open).toBe(false);
    el.querySelector<HTMLAnchorElement>('li[data-step="profile"] a')!.click();
    await settle();
    expect(fold.open).toBe(true);
    expect(el.querySelector<HTMLDetailsElement>('#limits-fold')!.open).toBe(false);
  });

  it('wears the LIVE stamp only at a Real money stage', async () => {
    const el = await render();
    await answerBroker(true);
    expect(el.querySelector('app-page-header app-mode-stamp')!.textContent).toContain('LIVE');
    expect(el.querySelector('ol.steps')!.classList).toContain('live');
    // Closed like the other folds (U-15), and it says what is set.
    const fold = el.querySelector<HTMLDetailsElement>('#settings-fold')!;
    expect(fold.open).toBe(false);
    expect(fold.querySelector('.now')!.textContent).toMatch(
      /^Real money, small\. Allocation \S+\.$/,
    );
  });

  it('lists every step before a broker is linked, the later ones locked (F34)', async () => {
    const el = await render({ portfolio: 'pf_p' });
    await answerPath(
      'pf_p',
      pathView(
        { portfolio_id: 'pf_p', stage: 'sim_paper' },
        { broker: { state: 'todo', place: 'connections' } },
      ),
    );
    expect(el.querySelectorAll('li.step')).toHaveLength(PATH_KEYS.length + 4);
    expect(el.querySelector('li[data-step="broker"] .state')!.textContent).toContain('Next step');
    const allocation = el.querySelector('li[data-step="allocation"]')!;
    expect(allocation.querySelector('.state')!.textContent).toContain('Needs a broker');
    expect(allocation.querySelector('a')).toBeNull();
    expect(el.textContent).not.toContain('gateway');
    expect(el.querySelector('li[data-step="mode"] .mark')!.textContent?.trim()).toBe('16');
    expect(el.querySelector('.progress')!.textContent).toContain('of 16');
    expect(el.querySelector('app-page-header app-mode-stamp')).toBeNull();
    // No real-money settings for a paper portfolio, but your own limits.
    expect(el.querySelector('app-live-settings')).toBeNull();
    expect(el.querySelector('#limits app-risk-limits-panel')).not.toBeNull();
    const picker = el.querySelector<HTMLSelectElement>('#gl-portfolio')!;
    expect(picker.value).toBe('pf_p');
  });

  it('reads the steps again when a setting below changes', async () => {
    const el = await render();
    await answerBroker();
    const settings = fixture.debugElement.query((d) => d.name === 'app-live-settings')!
      .componentInstance as StubSettings;
    // The stage card announces the stage it loaded: nothing to read again.
    settings.changed.emit({ kind: 'stage', stage: 'broker_paper' });
    http.expectNone('/api/portfolios/pf_b/live/stage');
    settings.changed.emit({ kind: 'allocation' });
    const fail = { status: 503, statusText: 'Unavailable' };
    for (const path of ['allocation', 'path', 'gate-report', 'rules']) {
      (await nextRequest(http, `/api/portfolios/pf_b/live/${path}`)).flush({}, fail);
    }
    await settle();
    expect(el.querySelector('app-error-state')).not.toBeNull();
  });

  it("shows No access for a portfolio that is not yours, never another one's steps", async () => {
    const el = await render({ portfolio: 'pf_other' });
    expect(el.textContent).toContain('No access');
    expect(el.querySelector('.stages')).toBeNull();
    http.expectNone('/api/portfolios/pf_b/live/stage');
  });

  it('reads the follows again when one changes elsewhere (REQ-QUAL-LIFT-5)', async () => {
    await render({ portfolio: 'pf_p' });
    await answerPath('pf_p');
    serverSaysMoved('follows');
    fixture.detectChanges();
    (await nextRequest(http, '/api/subscriptions')).flush(page([]));
    // The steps count the follows too.
    await answerPath('pf_p');
    await settle();
  });
});
