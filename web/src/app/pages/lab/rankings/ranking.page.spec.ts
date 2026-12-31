import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { TRADER, VIEWER } from '../../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../../testing/http';
import { CATALOG, LAB_RUN_VIEW, lockboxView } from '../../../../testing/lab-fixtures';
import type {
  Job,
  LabRunView,
  RankTestView,
  RankingHistoryView,
  RankingSystemView,
} from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { SessionService } from '../../../core/auth/session.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { JOB_FETCH, JOB_POLL_MS } from '../../../core/jobs/jobs.service';
import { FACTOR_CATALOG } from '../factors/factor-test-fixtures';
import { RankingPage } from './ranking.page';
import { RankingsPage } from './rankings.page';

const RANKING: RankingSystemView = {
  id: 'rks_1a',
  name: 'Trend first',
  version: 2,
  factor_count: 2,
  origin_id: 'rks_1a',
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-02T10:00:00Z',
  spec: {
    missing: 'middle',
    root: {
      kind: 'group',
      name: '',
      weight: 1,
      children: [
        { kind: 'factor', factor: 'mom_12_1', weight: 3, direction: 'higher' },
        { kind: 'factor', factor: 'low_vol_60', weight: 1, direction: 'lower' },
      ],
    },
  },
};
const FIRST_SPEC = {
  missing: 'middle' as const,
  root: { ...RANKING.spec.root, children: [RANKING.spec.root.children[0]] },
};
const HISTORY: RankingHistoryView = {
  ranking_id: 'rks_1a',
  current: 2,
  versions: [
    { version: 2, spec: RANKING.spec, factor_count: 2, created_at: '2026-12-02T10:00:00Z' },
    { version: 1, spec: FIRST_SPEC, factor_count: 1, created_at: '2026-12-01T10:00:00Z' },
  ],
  used_by: [
    { strategy_id: 'factor_1', strategy_name: 'My factor', status: 'shadow', version: 1 },
    { strategy_id: 'factor_2', strategy_name: 'Old one', status: 'retired', version: 1 },
  ],
};
const PASSED: LabRunView = {
  ...LAB_RUN_VIEW,
  verdict: 'pass',
  fitted_sha256: 'ab',
  survival_reports: [LAB_RUN_VIEW.survival_reports[0]],
};
const RANK_TEST: RankTestView = {
  status: 'ok',
  n_buckets: 2,
  n_decisions: 24,
  top_bucket: 2,
  trials: 3,
  capacity: { tested_cash: 1_000_000, doubling_cash: 5_000_000, currency: 'EUR', note: '' },
  buckets: [1, 2].map((b) => ({
    bucket: b,
    periods: (['whole', 'first_half', 'second_half'] as const).map((period) => ({
      period,
      start: '2020-01-01',
      end: '2024-12-31',
      yearly_return: b === 2 ? 0.12 : 0.03,
      excess_universe: b === 2 ? 0.04 : -0.05,
    })),
  })),
};

function job(id: string, kind: string, patch: Partial<Job> = {}): Job {
  return {
    id,
    kind,
    status: 'succeeded',
    progress: 1,
    created_at: '2026-12-02T10:00:00Z',
    params: {},
    ...patch,
  };
}

describe('RankingPage', () => {
  let fixture: ComponentFixture<RankingPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let sent: Record<string, unknown>;
  let needsJob: boolean;
  let labResult: LabRunView;
  const confirm = vi.fn();

  async function open(id: string, who = TRADER): Promise<void> {
    sent = {};
    needsJob = false;
    labResult = PASSED;
    confirm.mockReset().mockResolvedValue(true);
    TestBed.configureTestingModule({
      imports: [RankingPage],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: JOB_FETCH, useValue: () => Promise.reject(new Error('no stream')) },
        { provide: JOB_POLL_MS, useValue: 1 },
      ],
    });
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockImplementation(confirm);
    vi.spyOn(TestBed.inject(Router), 'navigate').mockImplementation((path) => {
      if (path[1] && path[0] === '/lab/rankings')
        fixture.componentRef.setInput('rankingId', path[1]);
      return Promise.resolve(true);
    });
    controller = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(who);
    await loading;
    fixture = TestBed.createComponent(RankingPage);
    fixture.componentRef.setInput('rankingId', id);
    el = fixture.nativeElement;
    document.body.append(el);
    fixture.detectChanges();
    await settle();
  }

  afterEach(() => {
    el.remove();
    controller.verify();
  });

  function respond(req: TestRequest): void {
    const { method, body } = req.request;
    const path = decodeURIComponent(new URL(req.request.url, 'http://localhost').pathname);
    if (method !== 'GET') sent[`${method} ${path}`] = body;
    switch (`${method} ${path}`) {
      case 'GET /api/factors':
        return req.flush(FACTOR_CATALOG);
      case 'GET /api/universes':
        return req.flush(page([{ id: 'sp40', kind: 'list', name: 'Forty', spec: {} }]));
      case 'GET /api/watchlists':
        return req.flush(page([]));
      case 'GET /api/lab/lockbox':
        return req.flush(lockboxView());
      case 'GET /api/catalog/strategies':
        return req.flush(CATALOG);
      case 'GET /api/factors/rankings/rks_1a':
        return req.flush(RANKING);
      case 'GET /api/factors/rankings/rks_1a/versions':
        return req.flush(HISTORY);
      case 'POST /api/factors/rankings':
        return req.flush({ ...RANKING, name: (body as { name: string }).name, version: 1 });
      case 'PATCH /api/factors/rankings/rks_1a':
        return req.flush({ ...RANKING, ...(body as object), version: 3 });
      case 'POST /api/factors/rankings/rks_1a@2/scores':
        if (needsJob)
          return req.flush(
            { status: 409, code: 'needs_job', detail: 'Run it as a background job.' },
            { status: 409, statusText: 'Conflict' },
          );
        return req.flush(SCORES);
      case 'POST /api/factors/rankings/rks_1a@2/scores/jobs':
        return req.flush(job('rs-1', 'ranking_scores', { status: 'queued', progress: 0 }));
      case 'GET /api/factors/rankings/rks_1a@2/scores/jobs/rs-1/result':
        return req.flush(SCORES);
      case 'POST /api/factors/rankings/rks_1a@2/explain':
        if (needsJob)
          return req.flush(
            { status: 409, code: 'needs_job', detail: 'Run it as a background job.' },
            { status: 409, statusText: 'Conflict' },
          );
        return req.flush(EXPLAINED);
      case 'POST /api/factors/rankings/rks_1a@2/explain/jobs':
        return req.flush(job('ex-1', 'ranking_explain', { status: 'queued', progress: 0 }));
      case 'GET /api/factors/rankings/rks_1a@2/explain/jobs/ex-1/result':
        return req.flush(EXPLAINED);
      case 'POST /api/factors/rank-tests':
        return req.flush(job('rt-1', 'factor_rank_test', { status: 'queued', progress: 0 }));
      case 'GET /api/factors/rank-tests/rt-1/result':
        return req.flush(RANK_TEST);
      case 'POST /api/lab/runs':
        return req.flush(job('lr-1', 'lab_run', { status: 'queued', progress: 0 }));
      case 'GET /api/lab/runs/lr-1/result':
        return req.flush(labResult);
      case 'POST /api/lab/runs/lr-1/register':
        labResult = { ...labResult, registered_strategy_id: 'factor_9', fitted_sha256: null };
        return req.flush(labResult);
    }
    const running = /^\/api\/jobs\/(\w+-1)$/.exec(path);
    if (running) return req.flush(job(running[1], 'any'));
    throw new Error(`unexpected ${method} ${path}`);
  }

  async function settle(rounds = 12): Promise<void> {
    for (let i = 0; i < rounds; i++) {
      controller.match(() => true).forEach(respond);
      await tick(5);
      fixture.detectChanges();
    }
  }

  const SCORES = {
    ranking_id: 'rks_1a',
    version: 2,
    as_of: '2026-12-01',
    factor_count: 2,
    names: [
      { ticker: 'AAA.US', score: 100, rank: 1, missing_factors: 0 },
      { ticker: 'BBB.US', score: 0, rank: 2, missing_factors: 1 },
    ],
    unscored: ['CCC.US'],
  };
  const EXPLAINED = {
    ranking_id: 'rks_1a',
    as_of: '2026-12-01',
    ticker: 'AAA.US',
    score: 100,
    rank: 1,
    ranked: 2,
    average: 80,
    missing_factors: 0,
    parts: [
      {
        factor: 'mom_12_1',
        groups: [],
        direction: 'higher',
        weight: 3,
        share: 0.75,
        value: 0.31,
        place: 1,
        ranked: 2,
        rank: 100,
        points: 75,
        score_part: 100,
        statements: [],
      },
    ],
  };

  function panel(title: string): HTMLElement {
    const h = [...el.querySelectorAll('h2')].find((x) => x.textContent!.trim() === title);
    if (!h) throw new Error(`no panel ${title}`);
    return h.closest('section')!;
  }
  function button(root: HTMLElement, name: string): HTMLButtonElement {
    const found = [...root.querySelectorAll('button')].find(
      (b) => (b.getAttribute('aria-label') ?? b.textContent!.trim()) === name,
    );
    if (!found) throw new Error(`no button ${name}`);
    return found;
  }
  async function press(root: HTMLElement, name: string): Promise<void> {
    button(root, name).click();
    fixture.detectChanges();
    await settle();
  }
  function type(selector: string, value: string, event = 'input'): void {
    const field = el.querySelector<HTMLInputElement>(selector)!;
    field.value = value;
    field.dispatchEvent(new Event(event));
    fixture.detectChanges();
  }

  it('starts a new ranking from an idea and saves it', async () => {
    await open('new');
    expect(el.textContent).toContain('Save the ranking to see who comes first');
    // Only the idea whose factors this library has is offered.
    expect(el.querySelectorAll('.starters button')).toHaveLength(1);
    await press(el, 'Trend and calm');
    expect(el.querySelector<HTMLInputElement>('#rk-name')!.value).toBe('Trend and calm');
    expect([...el.querySelectorAll('.share')].map((s) => s.textContent!.trim())).toEqual([
      'Part of the score: 66.7%',
      'Part of the score: 33.3%',
    ]);
    await press(el, 'Save the ranking');
    expect(sent['POST /api/factors/rankings']).toEqual({
      name: 'Trend and calm',
      spec: {
        missing: 'middle',
        root: {
          kind: 'group',
          name: '',
          weight: 1,
          children: [
            { kind: 'factor', factor: 'mom_12_1', weight: 2, direction: null },
            { kind: 'factor', factor: 'low_vol_60', weight: 1, direction: null },
          ],
        },
      },
    });
    expect(fixture.componentInstance.hasUnsavedChanges()).toBe(false);
    expect(panel('Who comes first')).toBeTruthy();
  });

  it('will not save without a name and a factor, and says so', async () => {
    await open('new');
    await press(el, 'Save the ranking');
    expect(sent['POST /api/factors/rankings']).toBeUndefined();
    expect(el.textContent).toContain('Give the ranking a name.');
    expect(el.textContent).toContain('Add at least one factor.');
  });

  it('adds a factor and a group, and an edit becomes the next version', async () => {
    await open('rks_1a');
    const editor = panel('Factors and weights');
    expect(button(editor, 'Save').disabled).toBe(true);
    await press(editor, 'Add a factor');
    expect(document.activeElement?.id).toBe('rk-search');
    expect(
      button(editor, 'Twelve-month return, skipping the last month. is in the ranking').disabled,
    ).toBe(true);
    await press(editor, 'Add Piotroski F-score, nine accounting checks.');
    expect(fixture.componentInstance.hasUnsavedChanges()).toBe(true);
    expect(el.textContent).toContain('Everything below uses version 2.');
    await press(editor, 'Save as version 3');
    const patch = sent['PATCH /api/factors/rankings/rks_1a'] as typeof RANKING;
    expect(patch.spec.root.children).toHaveLength(3);
    expect(fixture.componentInstance.hasUnsavedChanges()).toBe(false);
    expect(el.querySelector('.version')!.textContent).toContain('Version 3');
  });

  it('ranks the names and says why one has its score', async () => {
    await open('rks_1a');
    const list = panel('Who comes first');
    await press(list, 'Rank the names');
    expect(list.textContent).toContain('Pick a universe.');
    type('#rk-universe', 'sp40', 'change');
    await press(list, 'Rank the names');
    expect(sent['POST /api/factors/rankings/rks_1a@2/scores']).toMatchObject({
      universe_id: 'sp40',
    });
    expect(list.textContent).toContain('2 names on');
    expect(list.textContent).toContain('CCC.US');
    list.querySelector<HTMLButtonElement>('button.row-toggle')!.click();
    fixture.detectChanges();
    await settle();
    expect(sent['POST /api/factors/rankings/rks_1a@2/explain']).toMatchObject({
      ticker: 'AAA.US',
      universe_id: 'sp40',
    });
    expect(list.textContent).toContain('The points add up to the score of 100.');
  });

  it('ranks a big universe in the background', async () => {
    await open('rks_1a');
    needsJob = true;
    type('#rk-universe', 'sp40', 'change');
    await press(panel('Who comes first'), 'Rank the names');
    expect(panel('Who comes first').textContent).toContain('2 names on');
    expect(sent['POST /api/factors/rankings/rks_1a@2/scores/jobs']).toBeDefined();

    // the parts of one score in it need the background too
    panel('Who comes first').querySelector<HTMLButtonElement>('button.row-toggle')!.click();
    await settle();
    expect(sent['POST /api/factors/rankings/rks_1a@2/explain/jobs']).toMatchObject({
      ticker: 'AAA.US',
      universe_id: 'sp40',
    });
    expect(panel('Who comes first').textContent).toContain(
      'The points add up to the score of 100.',
    );
  });

  it('tests the ranking by its version and reads both halves', async () => {
    await open('rks_1a');
    type('#rk-universe', 'sp40', 'change');
    const test = panel('Did it work before?');
    await press(test, 'Test the ranking');
    expect(sent['POST /api/factors/rank-tests']).toMatchObject({
      factor: 'rks_1a@2',
      universe_id: 'sp40',
      n_buckets: 5,
    });
    expect(test.textContent).toContain('beat the whole list in both halves');
    expect(test.querySelector('.bars tr')!.textContent).toContain('+12.00%');
    expect(test.textContent).toContain('so far: 3.');
    // the money is in the currency the names trade in
    expect(document.body.textContent).toMatch(/costs double once about €5,000,000/);
  });

  it('goes from a test as a strategy to a trial on paper', async () => {
    await open('rks_1a');
    type('#rk-universe', 'sp40', 'change');
    type('#fr-hypothesis', 'Strong and calm names keep going.');
    type('#fr-premortem', 'A sharp turn in the market.');
    const run = panel('Test as a strategy');
    await press(run, 'Start lab run');
    expect(confirm.mock.calls[0][0].title).toContain('Trend first');
    expect(sent['POST /api/lab/runs']).toMatchObject({
      strategy: { params: { factor: 'rks_1a@2' } },
      premortem: 'A sharp turn in the market.',
      universe_id: 'sp40',
    });
    expect(run.textContent).toContain('see its factors and weights');
    await press(run, 'Put it on trial');
    const follow = run.querySelector<HTMLAnchorElement>('.next-step a.btn-primary')!;
    expect(follow.getAttribute('href')).toBe('/strategies/factor_9#follow-title');
  });

  it('shows who holds an older version and brings one back as a new one', async () => {
    await open('rks_1a');
    const versions = panel('Versions');
    expect(versions.textContent).toContain('1 strategy still uses an older version');
    expect(versions.querySelector('a[href="/strategies/factor_1"]')).toBeTruthy();
    await press(versions, 'Bring back version 1');
    expect(sent['PATCH /api/factors/rankings/rks_1a']).toEqual({ spec: FIRST_SPEC });
    expect(el.querySelectorAll('.lines li')).toHaveLength(1);
  });

  it('lets a viewer read and rank, and change nothing', async () => {
    await open('rks_1a', VIEWER);
    expect(el.querySelector('.remove')).toBeNull();
    expect(el.querySelector<HTMLInputElement>('#rk-name')!.disabled).toBe(true);
    expect([...el.querySelectorAll('button')].map((b) => b.textContent!.trim())).not.toContain(
      'Delete',
    );
    expect(button(panel('Who comes first'), 'Rank the names').disabled).toBe(false);
  });
});

describe('RankingsPage', () => {
  it('lists your rankings and offers a new one', async () => {
    TestBed.configureTestingModule({
      imports: [RankingsPage],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    const controller = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    await loading;
    const fixture = TestBed.createComponent(RankingsPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/factors/rankings')).flush(page([RANKING]));
    await tick(5);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('a[href="/lab/rankings/rks_1a"]')!.textContent).toContain(
      'Trend first',
    );
    expect(el.querySelector('a[href="/lab/rankings/new"]')).toBeTruthy();
  });
});
