import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, input, output } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { serverSaysMoved } from '../../../testing/console-events';
import { nextRequest, page, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { RiskLimitsPanel } from '../../shared/ui/risk-limits-panel';
import { GoingLivePage } from './going-live.page';
import { LivePathCard } from './live-path-card';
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

/** Every gate to real money, stubbed: the live-path-card spec covers it. */
@Component({ selector: 'app-live-path-card', template: 'gates of {{ portfolioId() }}' })
class StubPath {
  readonly portfolioId = input.required<string>();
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
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    TestBed.overrideComponent(GoingLivePage, {
      remove: {
        imports: [LiveSettings, RiskLimitsPanel, LivePathCard, LiveRecordCard, SealedRecordsCard],
      },
      add: { imports: [StubSettings, StubLimits, StubPath, StubRecord, StubSealed] },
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

  async function answerBroker(realMoney = false) {
    (await nextRequest(http, '/api/portfolios/pf_b/live/stage')).flush({
      portfolio_id: 'pf_b',
      stage: realMoney ? 'live_small' : 'broker_paper',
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

  it('says so when a step cannot be checked, and checks again on Try again', async () => {
    const el = await render();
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

  it('lists the eight steps in order with done or not and a link here', async () => {
    rememberPreview('pf_b', '2026-09-27T10:00:00Z');
    const el = await render();
    await answerBroker();
    expect(el.querySelector('app-error-state')).toBeNull();
    const steps = [...el.querySelectorAll('li.step')];
    expect(steps.map((s) => s.getAttribute('data-step'))).toEqual([
      'broker',
      'gateway',
      'stage',
      'allocation',
      'profile',
      'safeguards',
      'preview',
      'mode',
    ]);
    const state = (key: string) =>
      el.querySelector(`li[data-step="${key}"] .state`)!.textContent!.trim();
    expect(state('gateway')).toBe('Waiting for your admin');
    expect(state('allocation')).toBe('Done');
    expect(state('profile')).toBe('Not yet');
    expect(state('preview')).toBe('Done');
    expect(el.querySelector('.progress')!.textContent).toContain('of 8');
    expect(el.querySelector('app-page-header')!.textContent).toContain(
      'Sam at IBKR is at Broker paper.',
    );
    // The steps done bar is back (old going-live.page.ts:105).
    const bar = el.querySelector('[role="progressbar"][aria-label="Steps done"]')!;
    expect(bar.getAttribute('aria-valuemax')).toBe('8');
    expect(bar.getAttribute('aria-valuenow')).not.toBeNull();
    const profileLink = el.querySelector<HTMLAnchorElement>('li[data-step="profile"] a')!;
    // The settings are sections of this page now (F3).
    expect(profileLink.getAttribute('href')).toBe('/going-live?portfolio=pf_b#account-profile');
    expect(el.querySelector('app-live-settings')!.textContent).toContain('settings of pf_b');
    expect(el.querySelector('#limits app-risk-limits-panel')).not.toBeNull();
    // Every gate left, from the server, for paper and broker portfolios alike.
    expect(el.querySelector('#gates')!.textContent).toContain('gates of pf_b');
    // The first step still yours is the primary action.
    expect(el.querySelector('li[data-step="stage"] a')!.classList).toContain('btn-primary');
    expect(el.querySelector('li[data-step="profile"] a')!.classList).not.toContain('btn-primary');
    // No real money yet: a PAPER stamp and no brass.
    expect(el.querySelector('app-page-header app-mode-stamp')!.textContent).toContain('PAPER');
    expect(el.querySelector('ol.steps')!.classList).not.toContain('live');
  });

  it('wears the LIVE stamp only at a Real money stage', async () => {
    const el = await render();
    await answerBroker(true);
    expect(el.querySelector('app-page-header app-mode-stamp')!.textContent).toContain('LIVE');
    expect(el.querySelector('ol.steps')!.classList).toContain('live');
  });

  it('lists every step before a broker is linked, the later ones locked (F34)', async () => {
    const el = await render({ portfolio: 'pf_p' });
    const steps = [...el.querySelectorAll('ol.steps > li')].map((li) =>
      li.getAttribute('data-step'),
    );
    expect(steps).toEqual([
      'broker',
      'stage',
      'allocation',
      'profile',
      'safeguards',
      'preview',
      'mode',
    ]);
    expect(el.querySelector('li[data-step="broker"] .state')!.textContent).toContain('Not yet');
    const allocation = el.querySelector('li[data-step="allocation"]')!;
    expect(allocation.querySelector('.state')!.textContent).toContain('Needs a broker');
    expect(allocation.textContent).toContain('Set the most Stonks may hold');
    expect(allocation.querySelector('a')).toBeNull();
    expect(el.textContent).not.toContain('gateway');
    expect(el.querySelector('li[data-step="mode"] .mark')!.textContent?.trim()).toBe('7');
    expect(el.querySelector('.progress')!.textContent).toContain('of 7');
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
    for (const path of ['allocation', 'gate-report', 'rules']) {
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
    serverSaysMoved('follows');
    fixture.detectChanges();
    (await nextRequest(http, '/api/subscriptions')).flush(page([]));
    await settle();
  });
});
