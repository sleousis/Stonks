import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { BrokerInfo, DeploysView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, tick } from '../../../testing/http';
import { DeploysPage } from './deploys.page';
import {
  liveImpactLine,
  phaseTone,
  phaseWords,
  releaseText,
  resultTone,
  resultWords,
  secondsText,
  withLiveImpact,
} from './deploy-labels';
import { versionText } from '../../shared/version-text';

const NOW = '2026-12-06T10:00:00Z';

function view(patch: Partial<DeploysView> = {}): DeploysView {
  return {
    enabled: true,
    note: null,
    deployer_stale: false,
    deployer_age_s: 20,
    state: {
      phase: 'deferred',
      target: { sha: '3333333cccc', pr: 113, title: 'New screen' },
      running: null,
      blockers: [{ kind: 'lab_run', label: "lab run 'Momentum' is running", since: NOW }],
      paused: null,
      installer_update_waiting: false,
      updated_at: NOW,
    },
    running: { sha: '2222222bbbb', pr: 112, title: 'Faster ticks', since: NOW },
    previous: { sha: '1111111aaaa', pr: 111, title: 'Old', since: null },
    rollback: {
      available: true,
      target: { sha: '1111111aaaa', pr: 111, title: 'Old', since: null },
      reason: '',
    },
    history: [
      {
        id: 'd1',
        sha: '2222222bbbb',
        pr: 112,
        title: 'Faster ticks',
        trigger: 'auto',
        result: 'deployed',
        started_at: NOW,
        ended_at: NOW,
        duration_s: 180,
        downtime_s: 30,
        migrations_applied: false,
      },
    ],
    dora: {
      window_days: 30,
      deploys: 4,
      deploys_per_week: 0.93,
      lead_time_median_s: 720,
      change_failure_rate: 0.25,
      time_to_restore_median_s: 3600,
    },
    commands: [],
    ...patch,
  } as DeploysView;
}

describe('deploy labels', () => {
  it('names phases and results in words, with a tone that is never colour alone', () => {
    expect(phaseWords('draining')).toBe('Preparing to restart');
    expect(phaseWords('something_new')).toBe('Something new');
    expect(phaseTone('failed_down')).toBe('negative');
    expect(phaseTone('swapping')).toBe('progress');
    expect(resultWords('no_runtime_change')).toBe('Docs only');
    expect(resultTone('rolled_back')).toBe('warn');
  });

  it('always shows a sha with its PR, and short durations', () => {
    expect(releaseText({ sha: 'abcdef123456', pr: 112, title: 'Faster ticks' })).toBe(
      '#112 Faster ticks (abcdef1)',
    );
    expect(releaseText({ sha: 'abcdef123456' })).toBe('abcdef1');
    expect(releaseText(null)).toBe('None');
    expect(secondsText(45)).toBe('45 s');
    expect(secondsText(720)).toBe('12 min');
    expect(secondsText(5400)).toBe('1.5 h');
    expect(secondsText(null)).toBe('–');
    expect(
      versionText({
        version: '1.0.0',
        short_sha: 'abcdef1',
        sha: 'abcdef12',
        pr: 112,
        source: 'release',
      }),
    ).toBe('Stonks 1.0.0 · abcdef1 (#112)');
    expect(versionText({ version: '1.0.0', source: 'unknown' })).toBe('Stonks 1.0.0');
  });
});

describe('liveImpactLine (OPS-XC-7)', () => {
  const sim: BrokerInfo = {
    kind: 'simulated',
    paper: true,
    allow_live: false,
    credentials_configured: false,
    real_money_books: 0,
    trades_real_money: false,
  };

  it('says no live order is affected when nothing trades real money', () => {
    expect(liveImpactLine({ ...sim, real_money_books: 0 })).toBe(
      'No portfolio trades real money, so no live order is affected.',
    );
  });

  it('names the real-money portfolios and how the restart waits for them', () => {
    const line = liveImpactLine({ ...sim, real_money_books: 2, trades_real_money: true });
    expect(line).toContain('Real money: 2 portfolios trade live.');
    expect(line).toContain('approved tickets');
  });

  it('names a live broker account', () => {
    const line = liveImpactLine({
      ...sim,
      kind: 'alpaca',
      paper: false,
      trades_real_money: true,
    });
    expect(line).toContain('the broker is a live account');
  });

  it('never claims no real money when the broker could not be read', () => {
    expect(liveImpactLine(null)).toContain('Could not read');
    const unread = { ...sim, real_money_books: null, trades_real_money: null };
    expect(liveImpactLine(unread)).toContain('Could not read');
    expect(
      withLiveImpact({ title: 'x', message: 'y', confirmLabel: 'z' }, unread).ticket?.live,
    ).toBe(true);
  });
});

describe('DeploysPage', () => {
  let fixture: ComponentFixture<DeploysPage>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.fn>;

  async function load(body: DeploysView): Promise<void> {
    (await nextRequest(http, '/api/deploys')).flush(body);
    await tick(5);
    fixture.detectChanges();
  }

  function button(text: string): HTMLButtonElement {
    const found = [...el.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent!.trim() === text,
    );
    if (!found) throw new Error(`no button ${text}`);
    return found;
  }

  function typeReason(text: string): void {
    const input = el.querySelector<HTMLInputElement>('#deploy-reason')!;
    input.value = text;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  beforeEach(() => {
    confirm = vi.fn().mockResolvedValue(true);
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: ConfirmService, useValue: { confirm } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(DeploysPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => {
    fixture.destroy();
    http.match(() => true).forEach((r) => r.flush(view()));
  });

  it('shows the running release, what the update waits for, the figures and history', async () => {
    await load(view());
    const text = el.textContent!;
    expect(text).toContain('#112 Faster ticks (2222222)');
    expect(text).toContain('Put off');
    expect(text).toContain("Waiting: lab run 'Momentum' is running");
    expect(text).toContain('#113 New screen (3333333)');
    expect(text).toContain('12 min');
    expect(text).toContain('25%');
    expect(text).toContain('Deployed');
    expect(text).toContain('Roll back returns to #111 Old (1111111)');
  });

  it('says when automatic updates are off, with the way to turn them on', async () => {
    await load(
      view({ enabled: false, note: 'Automatic updates are off on this server.', state: null }),
    );
    expect(el.textContent).toContain('Automatic updates are off on this server.');
    expect(el.querySelector('#deploy-reason')).toBeNull();
  });

  it('warns when the deployer is silent, paused or the app stopped after a failed update', async () => {
    const base = view();
    await load(
      view({
        deployer_stale: true,
        deployer_age_s: 720,
        state: {
          ...base.state!,
          phase: 'failed_down',
          paused: { by: 'Ana', reason: 'family dinner demo', at: NOW },
        },
      }),
    );
    const text = el.textContent!;
    expect(text).toContain('The deployer has not reported for 12 min');
    expect(text).toContain('Stonks is stopped after a failed update.');
    expect(text).toContain('Automatic updates are paused by Ana: "family dinner demo"');
    expect(button('Resume updates')).toBeTruthy();
  });

  it('warns when the deployer runs older code than the app (REQ-OPS-CD-63)', async () => {
    const base = view();
    const warning = "The deployer runs 93d8db0, older than the app's 6e8ff20.";
    await load(view({ state: { ...base.state!, deployer: { sha: '93d8db0', warning } } }));
    expect(el.querySelector('[data-testid="deployer-lag"]')?.textContent).toContain(warning);
  });

  it('needs a reason, confirms, then sends Pause and clears the reason', async () => {
    await load(view());
    expect(button('Pause updates').disabled).toBe(true);
    typeReason('demo tonight');
    expect(button('Pause updates').disabled).toBe(false);
    button('Pause updates').click();
    await tick(5);
    expect(confirm).toHaveBeenCalledTimes(1);
    const post = await nextRequest(http, '/api/deploys/commands', 'POST');
    expect(post.request.body).toEqual({ action: 'pause', reason: 'demo tonight' });
    post.flush({ id: 'c1', action: 'pause', actor: 'user:ada', reason: 'demo tonight', at: NOW });
    await tick(5);
    fixture.detectChanges();
    expect(el.querySelector<HTMLInputElement>('#deploy-reason')!.value).toBe('');
  });

  it('names real money on Deploy now with a LIVE ticket, never on Pause (OPS-XC-7)', async () => {
    confirm.mockResolvedValue(false);
    (await nextRequest(http, '/api/brokers')).flush({
      kind: 'simulated',
      paper: true,
      allow_live: false,
      credentials_configured: false,
      real_money_books: 2,
      trades_real_money: true,
    });
    await load(view());
    typeReason('ship it');
    button('Deploy now').click();
    await tick(5);
    const options = confirm.mock.calls[0][0];
    expect(options.message).toContain('Real money: 2 portfolios trade live.');
    expect(options.ticket).toEqual(expect.objectContaining({ live: true }));
    confirm.mockClear();
    button('Pause updates').click();
    await tick(5);
    expect(confirm.mock.calls[0][0].ticket).toBeUndefined();
    expect(confirm.mock.calls[0][0].message).not.toContain('Real money');
  });

  it('sends nothing when the confirm is cancelled', async () => {
    confirm.mockResolvedValue(false);
    await load(view());
    typeReason('ship it');
    button('Deploy now').click();
    await tick(5);
    expect(http.match((r) => r.url === '/api/deploys/commands')).toHaveLength(0);
  });

  it('rolls back through its own route, and explains when it cannot', async () => {
    await load(view());
    typeReason('the new screen is broken');
    button('Roll back').click();
    await tick(5);
    expect(confirm.mock.calls[0][0].tone).toBe('danger');
    const post = await nextRequest(http, '/api/deploys/rollback', 'POST');
    expect(post.request.body).toEqual({ reason: 'the new screen is broken' });
    post.flush({ id: 'c2', action: 'rollback', actor: 'user:ada', reason: 'x', at: NOW });
    await tick(5);
    (await nextRequest(http, '/api/deploys')).flush(
      view({
        rollback: {
          available: false,
          target: null,
          reason: 'The running version changed the database (migration 068).',
        },
      }),
    );
    await tick(5);
    fixture.detectChanges();
    typeReason('again');
    expect(button('Roll back').disabled).toBe(true);
    expect(el.querySelector('#rollback-why')!.textContent).toContain('migration 068');
  });

  it('holds Deploy now while an update runs, and lists recent commands with their outcome', async () => {
    const base = view();
    await load(
      view({
        state: { ...base.state!, phase: 'swapping', blockers: [] },
        commands: [
          {
            id: 'c9',
            action: 'deploy_now',
            actor: 'user:ada',
            reason: 'ship it',
            at: NOW,
            outcome: 'refused',
            detail: 'A deploy is running (step: swapping).',
            done_at: NOW,
          },
        ],
      }),
    );
    typeReason('ship it');
    expect(button('Deploy now').disabled).toBe(true);
    const text = el.textContent!;
    expect(text).toContain('Restarting');
    expect(text).toContain('Refused');
    expect(text).toContain('A deploy is running (step: swapping).');
  });
});
