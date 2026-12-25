import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import type { MeView, UniverseView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { type JobHandle, JobsService } from '../../core/jobs/jobs.service';
import { isoDay } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { ADMIN, TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { provideFakeDataCoverage } from '../../../testing/fake-data-coverage';
import { UniverseDetailPage } from './universe-detail.page';

const UNIVERSE: UniverseView = {
  id: 'us-big',
  name: 'US large caps',
  description: 'Liquid names',
  kind: 'rule',
  spec: { rebalance: 'monthly', start: '2025-01-02' },
  member_count: 2,
  refreshed_at: '2026-09-25T06:00:00Z',
};

function finished(jobId: string): JobHandle {
  const event = { job_id: jobId, status: 'succeeded', progress: 1 } as const;
  return {
    jobId,
    event: signal(event),
    status: signal('succeeded'),
    progress: signal(1),
    message: signal(null),
    error: signal(null),
    errorDetail: signal(null),
    done: signal(true),
    finished: Promise.resolve(event),
    stop: () => undefined,
  };
}

describe('UniverseDetailPage', () => {
  let fixture: ComponentFixture<UniverseDetailPage>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.fn>;
  /** Who is signed in; a describe block can change it in beforeAll. */
  let me: MeView = ADMIN;

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  function button(text: string): HTMLButtonElement | undefined {
    return [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
  }

  const SPANS = [
    { ticker: 'OLD.US', start_date: '2020-01-02', end_date: '2024-03-01' },
    { ticker: 'AAPL.US', start_date: null, end_date: null },
  ];

  async function flushHistory(items = SPANS, total = items.length): Promise<void> {
    const req = await nextRequest(http, '/api/universes/us-big/history');
    req.flush({ items, total, limit: 50, offset: 0 });
  }

  async function flushMembers(tickers: string[], asOf = '2026-09-26'): Promise<void> {
    const req = await nextRequest(http, '/api/universes/us-big/members');
    req.flush({ universe_id: 'us-big', as_of: asOf, tickers, count: tickers.length });
  }

  const COVERAGE = {
    universe_id: 'us-big',
    expected: 2,
    years: [
      { year: 2025, as_of: '2025-06-30', members: 2, share: 1, thin: false },
      { year: 2026, as_of: '2026-06-30', members: 2, share: 1, thin: false },
    ],
    thin_until: null,
    warning: null,
  };

  async function flushCoverage(body: object = COVERAGE): Promise<void> {
    (await nextRequest(http, '/api/universes/us-big/coverage')).flush(body);
  }

  beforeEach(async () => {
    confirm = vi.fn().mockResolvedValue(true);
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideFakeDataCoverage(),
        { provide: ConfirmService, useValue: { confirm } },
        { provide: JobsService, useValue: { track: (id: string) => finished(id) } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const signingIn = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(me);
    await signingIn;
    fixture = TestBed.createComponent(UniverseDetailPage);
    fixture.componentRef.setInput('id', 'us-big');
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, '/api/universes/us-big')).flush(UNIVERSE);
    await flushMembers(['AAPL.US', 'MSFT.US']);
    await flushHistory();
    await flushCoverage();
    await settle();
  });

  afterEach(() => http.verify());

  it('counts the members per year and warns when the history thins (REQ-UNIV-SET-20)', async () => {
    const section = el.querySelector('[aria-labelledby="coverage-title"]')!;
    expect(section.textContent).toContain('against 2 today');
    expect(section.querySelector('.thin')).toBeNull();
    // Newest year first.
    const years = [...section.querySelectorAll('tbody tr')].map((tr) => tr.textContent);
    expect(years[0]).toContain('2026');

    fixture.componentInstance['coverage'].reload();
    fixture.detectChanges();
    await flushCoverage({
      universe_id: 'us-big',
      expected: 500,
      years: [
        { year: 2010, as_of: '2010-06-30', members: 304, share: 0.608, thin: true },
        { year: 2026, as_of: '2026-06-30', members: 500, share: 1, thin: false },
      ],
      thin_until: 2010,
      warning: 'The history thins out going back.',
    });
    await settle();
    expect(section.querySelector('.thin')?.textContent).toContain(
      'Backtests up to 2010 may favour the names that survived.',
    );
    expect(section.textContent).toContain('61%, thin');
  });

  it('says when the count fails, with a retry, and when there is nothing to count', async () => {
    fixture.componentInstance['coverage'].reload();
    fixture.detectChanges();
    (await nextRequest(http, '/api/universes/us-big/coverage')).flush(
      { title: 'Server error', status: 500, detail: 'The lake is busy.' },
      { status: 500, statusText: 'Server error' },
    );
    await settle();
    const section = el.querySelector('[aria-labelledby="coverage-title"]')!;
    expect(section.querySelector('app-error-state')?.textContent).toContain(
      'Could not count the members per year',
    );
    [...section.querySelectorAll('button')]
      .find((b) => b.textContent?.includes('Try again'))!
      .click();
    await flushCoverage({ universe_id: 'us-big', expected: null, years: [] });
    await settle();
    expect(section.querySelector('app-empty-state')?.textContent).toContain('Nothing to count yet');
  });

  it('marks members out of date, and names the zone of the refresh time (SET-26, XC-12)', async () => {
    expect(el.querySelector('.out-of-date')).toBeNull();
    expect(el.querySelector('.facts .zone')?.textContent).toContain('Your time,');
    fixture.componentInstance['universe'].set({ ...UNIVERSE, stale: true });
    fixture.detectChanges();
    expect(el.querySelector('.out-of-date')?.textContent).toContain(
      'The members may be out of date.',
    );
    // A failed refresh has its own notice, so the two never stack.
    fixture.componentInstance['universe'].set({
      ...UNIVERSE,
      stale: true,
      refresh_failed_at: '2026-09-26T06:00:00Z',
      refresh_error: 'No answer.',
    });
    fixture.detectChanges();
    expect(el.querySelector('.out-of-date')).toBeNull();
    expect(el.querySelector('.refresh-failed')).not.toBeNull();
  });

  it('labels the members date, and a UTC default as such (SET-14, XC-12)', async () => {
    const members = el.querySelector('[aria-labelledby="members-title"]')!;
    expect(members.querySelector('#m-date-hint')?.textContent).toContain('A calendar day.');
    expect(members.querySelector('.section-head')?.textContent).not.toContain('UTC');
    fixture.componentInstance['members'].set({
      universe_id: 'us-big',
      as_of: '2026-09-26',
      tickers: ['AAPL.US'],
      count: 1,
      as_of_default: true,
    });
    fixture.detectChanges();
    expect(members.querySelector('.section-head')?.textContent).toContain('today in UTC');
  });

  it('shows the facts, the definition and members today', () => {
    expect(el.querySelector('h1')!.textContent).toContain('US large caps');
    expect(el.textContent).toContain('Rule');
    expect(el.textContent).toContain('"rebalance": "monthly"');
    const members = el.querySelector('[aria-labelledby="members-title"]')!;
    const rows = [...members.querySelectorAll('tbody tr')].map((tr) => tr.textContent?.trim());
    expect(rows).toEqual(['AAPL.US', 'MSFT.US']);
    expect(el.querySelector<HTMLInputElement>('#m-date')!.value).toBe(isoDay());
  });

  it('says where to pick it in the lab, in the lab words', () => {
    const hint = el.querySelector('.lab-hint')!;
    expect(hint.textContent).toContain('Tickers to test');
    expect(hint.querySelector('a')).toBeNull();
    // The definition as JSON sits under Advanced.
    const spec = el.querySelector('details.advanced')!;
    expect(spec.querySelector('summary')!.textContent).toContain('Definition');
  });

  it('fills a list just created without asking (?fill=1)', async () => {
    const list: UniverseView = { ...UNIVERSE, kind: 'list', member_count: null };
    const second = TestBed.createComponent(UniverseDetailPage);
    second.componentRef.setInput('id', 'us-big');
    second.componentRef.setInput('fill', '1');
    second.detectChanges();
    (await nextRequest(http, '/api/universes/us-big')).flush(list);
    await flushMembers([]);
    await flushHistory([]);
    await flushCoverage();
    for (let i = 0; i < 4; i++) {
      await tick();
      second.detectChanges();
    }
    (await nextRequest(http, '/api/universes/us-big/refresh', 'POST')).flush({ id: 'job_f' });
    expect(confirm).not.toHaveBeenCalled();
    (await nextRequest(http, '/api/universes/refresh/job_f/result')).flush({
      universe_id: 'us-big',
      kind: 'list',
      members: 2,
      current_members: 2,
      spans: 2,
      warnings: [],
    });
    (await nextRequest(http, '/api/universes/us-big')).flush({ ...list, member_count: 2 });
    await flushMembers(['AAPL.US', 'MSFT.US']);
    await flushHistory();
    await flushCoverage();
    for (let i = 0; i < 4; i++) {
      await tick();
      second.detectChanges();
    }
  });

  it('links to the lab with this universe picked (17.9)', () => {
    const link = [...el.querySelectorAll<HTMLAnchorElement>('a')].find(
      (a) => a.textContent?.trim() === 'Test in the lab',
    )!;
    expect(link.getAttribute('href')).toBe('/lab?universe=us-big');
  });

  it('5,000 members render one page', async () => {
    const tickers = Array.from({ length: 5000 }, (_, i) => `T${String(i).padStart(4, '0')}.US`);
    const date = el.querySelector<HTMLInputElement>('#m-date')!;
    date.value = '2024-01-02';
    date.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    await flushMembers(tickers, '2024-01-02');
    await settle();
    const members = el.querySelector('[aria-labelledby="members-title"]')!;
    expect(members.querySelectorAll('tbody tr').length).toBeLessThanOrEqual(50);
    expect(members.textContent).toContain('of 5000');
    expect(members.querySelector('.chips')).toBeNull();

    const find = el.querySelector<HTMLInputElement>('#m-find')!;
    find.value = 't4999';
    find.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect([...members.querySelectorAll('tbody tr')].map((tr) => tr.textContent?.trim())).toEqual([
      'T4999.US',
    ]);
  });

  it('result 500 after success shows inline error with retry (refresh)', async () => {
    button('Refresh')!.click();
    (await nextRequest(http, '/api/universes/us-big/refresh', 'POST')).flush({ id: 'job_r' });
    (await nextRequest(http, '/api/universes/refresh/job_r/result')).flush(
      { title: 'x', status: 500, detail: 'Result store unavailable.' },
      { status: 500, statusText: 'Server Error' },
    );
    // The membership changed either way, so the page reloads it.
    (await nextRequest(http, '/api/universes/us-big')).flush(UNIVERSE);
    await flushMembers(['AAPL.US', 'MSFT.US']);
    await flushHistory();
    await flushCoverage();
    await settle();
    const error = el.querySelector('app-job-progress app-error-state')!;
    expect(error.textContent).toContain('Refresh finished, but its result could not load');
    error.querySelector('button')!.click();
    (await nextRequest(http, '/api/universes/refresh/job_r/result')).flush({
      universe_id: 'us-big',
      kind: 'rule',
      members: 5,
      current_members: 3,
      spans: 6,
      warnings: [],
    });
    await settle();
    expect(el.querySelector('[aria-label="Refresh result"]')).not.toBeNull();
    expect(el.querySelector('app-job-progress app-error-state')).toBeNull();
  });

  it('result 500 after success shows inline error with retry (fetch missing data)', async () => {
    button('Fetch missing data')!.click();
    (await nextRequest(http, '/api/universes/us-big/ensure', 'POST')).flush({ id: 'job_e' });
    (await nextRequest(http, '/api/universes/ensure/job_e/result')).flush(
      { title: 'x', status: 500, detail: 'Result store unavailable.' },
      { status: 500, statusText: 'Server Error' },
    );
    await settle();
    const error = el.querySelector('app-job-progress app-error-state')!;
    expect(error.textContent).toContain(
      'Fetch missing data finished, but its result could not load',
    );
    error.querySelector('button')!.click();
    (await nextRequest(http, '/api/universes/ensure/job_e/result')).flush({
      interval: '1d',
      start: '2025-01-01',
      end: '2025-06-30',
      source: 'eodhd',
      tickers_requested: 3,
      tickers_fetched: 2,
      tickers_up_to_date: 1,
      tickers_failed: 0,
      warnings: [],
      failed: [],
    });
    await settle();
    expect(el.querySelector('[aria-label="Fetch missing data result"]')).not.toBeNull();
  });

  it('reads members on another date', async () => {
    const date = el.querySelector<HTMLInputElement>('#m-date')!;
    date.value = '2020-01-02';
    date.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/universes/us-big/members');
    expect(req.request.urlWithParams).toContain('as_of=2020-01-02');
    req.flush({ universe_id: 'us-big', as_of: '2020-01-02', tickers: [], count: 0 });
    await settle();
    expect(el.textContent).toContain('No members on this date');
  });

  it('refreshes, follows the job and shows the counts and warnings', async () => {
    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    button('Refresh')!.click();
    (await nextRequest(http, '/api/universes/us-big/refresh', 'POST')).flush({ id: 'job_r' });
    (await nextRequest(http, '/api/universes/refresh/job_r/result')).flush({
      universe_id: 'us-big',
      kind: 'rule',
      members: 5,
      current_members: 3,
      spans: 6,
      warnings: ['OLD.US has no dates'],
    });
    (await nextRequest(http, '/api/universes/us-big')).flush({ ...UNIVERSE, member_count: 5 });
    await flushMembers(['AAPL.US', 'MSFT.US', 'NVDA.US']);
    await flushHistory();
    await flushCoverage();
    await settle();
    expect(success).toHaveBeenCalledWith('Refreshed US large caps: 3 members today.');
    const result = el.querySelector('[aria-label="Refresh result"]')!;
    expect(result.textContent).toContain('6');
    expect(el.textContent).toContain('OLD.US has no dates');
    expect(el.querySelector('app-job-progress')!.textContent).toContain('Finished.');
  });

  it('ensures data over the window and reports what it fetched', async () => {
    const start = el.querySelector<HTMLInputElement>('#e-start')!;
    start.value = '2025-01-01';
    start.dispatchEvent(new Event('change'));
    const end = el.querySelector<HTMLInputElement>('#e-end')!;
    end.value = '2025-06-30';
    end.dispatchEvent(new Event('change'));
    fixture.detectChanges();

    expect(confirm).not.toHaveBeenCalled();
    button('Fetch missing data')!.click();
    const post = await nextRequest(http, '/api/universes/us-big/ensure', 'POST');
    expect(post.request.body).toEqual({
      start: '2025-01-01',
      end: '2025-06-30',
      interval: '1d',
      source: null,
    });
    post.flush({ id: 'job_e' });
    (await nextRequest(http, '/api/universes/ensure/job_e/result')).flush({
      interval: '1d',
      start: '2025-01-01',
      end: '2025-06-30',
      source: 'eodhd',
      tickers_requested: 3,
      tickers_fetched: 2,
      tickers_up_to_date: 1,
      tickers_failed: 0,
      warnings: [],
      failed: [],
    });
    await settle();
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ confirmLabel: 'Fetch missing data' }),
    );
    const result = el.querySelector('[aria-label="Fetch missing data result"]')!;
    expect(result.textContent).toContain('Fetched');
    expect(result.textContent).toContain('2025-01-01 to 2025-06-30');
  });

  it('refuses an inverted window', async () => {
    const start = el.querySelector<HTMLInputElement>('#e-start')!;
    // Set both ends, so the test does not depend on today's date.
    const end = el.querySelector<HTMLInputElement>('#e-end')!;
    end.value = '2025-01-01';
    end.dispatchEvent(new Event('change'));
    start.value = '2025-06-01';
    start.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    button('Fetch missing data')!.click();
    await settle();
    expect(el.textContent).toContain('start date must be on or before');
    expect(confirm).not.toHaveBeenCalled();
  });

  it('shows who joined and left, finds a ticker and pages on', async () => {
    const history = el.querySelector('[aria-labelledby="history-title"]')!;
    const rows = [...history.querySelectorAll('tbody tr')].map((tr) => tr.textContent);
    expect(rows[0]).toContain('OLD.US');
    expect(rows[0]).toContain('2024-03-01');
    expect(rows[1]).toContain('From the start');
    expect(rows[1]).toContain('Still a member');
    expect(history.textContent).toContain('2 spans');

    const find = el.querySelector<HTMLInputElement>('#h-find')!;
    find.value = 'old';
    find.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/universes/us-big/history');
    expect(req.request.urlWithParams).toContain('ticker=old');
    req.flush({ items: [SPANS[0]], total: 120, limit: 50, offset: 0 });
    await settle();
    button('Show more (1 of 120)')!.click();
    const more = await nextRequest(http, '/api/universes/us-big/history');
    expect(more.request.urlWithParams).toContain('limit=100');
    more.flush({ items: SPANS, total: 120, limit: 100, offset: 0 });
    await settle();
  });

  it('edits the definition in place and says to refresh', async () => {
    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    button('Edit')!.click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/universes')).flush({
      items: [UNIVERSE],
      total: 1,
      limit: 500,
      offset: 0,
    });
    (await nextRequest(http, '/api/screener/metrics')).flush([]);
    await settle();
    const panel = el.querySelector('#edit-panel')!;
    expect(panel.querySelector<HTMLInputElement>('#u-name')!.value).toBe('US large caps');
    button('Save changes')!.click();
    const put = await nextRequest(http, '/api/universes/us-big', 'PUT');
    expect(put.request.body).toMatchObject({ kind: 'rule', name: 'US large caps' });
    put.flush({ ...UNIVERSE, updated_at: '2026-09-26T08:00:00Z' });
    await settle();
    expect(el.querySelector('#edit-panel')).toBeNull();
    expect(success).toHaveBeenCalledWith('Saved US large caps. Refresh it to rebuild the members.');
    // Changed after the last refresh: the page says the members are behind.
    expect(el.querySelector('.notice')?.textContent).toContain('changed after the last refresh');
  });

  it('deletes after typing the id, then goes back to the list', async () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    button('Delete')!.click();
    const del = await nextRequest(http, '/api/universes/us-big', 'DELETE');
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ typedConfirmation: 'us-big', tone: 'danger' }),
    );
    del.flush(UNIVERSE);
    await settle();
    expect(navigate).toHaveBeenCalledWith(['/universes']);
  });

  it('lists what uses the universe when a delete is refused, as plain text', async () => {
    button('Delete')!.click();
    const del = await nextRequest(http, '/api/universes/us-big', 'DELETE');
    del.flush(
      {
        title: 'Universe in use',
        status: 409,
        detail: 'in use',
        code: 'universe_in_use',
        used_by: [
          { kind: 'production', id: 'production.universe' },
          { kind: 'strategy', id: 'mom_1', status: 'active' },
          { kind: 'universe', id: 'cheap', name: '<img src=x onerror=alert(1)>' },
          { kind: 'screen_alert' },
        ],
      },
      { status: 409, statusText: 'Conflict' },
    );
    await settle();
    const items = [...el.querySelectorAll('.used-by li')].map((li) => li.textContent?.trim());
    expect(items).toEqual([
      'The daily trading run',
      'Strategy mom_1',
      'Rule universe <img src=x onerror=alert(1)>',
      'A screen alert of another person',
    ]);
    expect(el.querySelector('.used-by img')).toBeNull();
  });

  async function reloadAs(view: Partial<UniverseView>): Promise<void> {
    fixture.componentInstance['universe'].reload();
    fixture.detectChanges();
    (await nextRequest(http, '/api/universes/us-big')).flush({ ...UNIVERSE, ...view });
    await settle();
  }

  it('says the last refresh failed, why, and which members stand', async () => {
    expect(el.querySelector('.refresh-failed')).toBeNull();
    await reloadAs({
      refresh_failed_at: '2026-09-26T06:00:00Z',
      refresh_error: 'The data source did not answer. Try again later.',
    });
    const note = el.querySelector('.refresh-failed')!.textContent!;
    expect(note).toContain('The last refresh did not finish');
    expect(note).toContain('The data source did not answer.');
    expect(note).toContain('still those of the last good refresh');
  });

  it('says who made it and who changed it last (REQ-UNIV-SET-17)', async () => {
    await reloadAs({
      owner_id: 'usr_1',
      owner_name: 'Dora',
      changed_by: 'Nikos',
      changed_at: '2026-09-01T10:00:00Z',
      can_edit: false,
    });
    const fact = (id: string) => el.querySelector(`[data-testid="${id}"] dd`)!.textContent!;
    expect(fact('made-by')).toContain('Dora');
    expect(fact('changed-by')).toContain('Nikos');
    const off = ['Refresh', 'Edit', 'Delete'].map(
      (word) =>
        [...el.querySelectorAll<HTMLButtonElement>('button')].find(
          (b) => b.textContent!.trim() === word,
        )!.disabled,
    );
    expect(off).toEqual([true, true, true]);
  });

  it('says so when nobody is on record', async () => {
    await reloadAs({ owner_id: null, owner_name: null, changed_by: null, changed_at: null });
    expect(el.querySelector('[data-testid="made-by"] dd')!.textContent).toContain('Not recorded');
    expect(el.querySelector('[data-testid="changed-by"] dd')!.textContent).toContain(
      'Not recorded',
    );
  });

  it('says so when everyone can read a private universe because it is in use', async () => {
    expect(el.querySelector('.open-note')).toBeNull();
    await reloadAs({ shared: false, open_to_all: true });
    expect(el.querySelector('.open-note')!.textContent).toContain('Everyone who signs in can read');
  });

  it('shows a name and description from a person as text, never as markup', async () => {
    await reloadAs({ name: '<b>bold</b>', description: '<script>alert(1)</script>' });
    const header = el.querySelector('app-page-header')!;
    expect(header.textContent).toContain('<b>bold</b>');
    expect(header.textContent).toContain('<script>alert(1)</script>');
    expect(header.querySelector('b, script')).toBeNull();
  });

  describe('as a trader', () => {
    beforeAll(() => (me = TRADER));
    afterAll(() => (me = ADMIN));

    it('can refresh and fetch data, but only admins delete', () => {
      expect(button('Refresh')!.disabled).toBe(false);
      expect(button('Fetch missing data')!.disabled).toBe(false);
      expect(button('Delete')!.disabled).toBe(true);
      expect(button('Edit')!.disabled).toBe(false);
      expect(el.querySelector('app-page-header')!.textContent).toContain('Admins only.');
      expect(el.textContent).not.toContain('the lake');
      // The JSON definition and the data source are for admins.
      expect(el.textContent).not.toContain('"rebalance"');
      expect(el.querySelector('#e-source')).toBeNull();
    });
  });
});
