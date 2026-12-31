import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import type { ComponentFixture } from '@angular/core/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { formatDate } from '../../core/format/format';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { JobsService } from '../../core/jobs/jobs.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { TRADER, problem } from '../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../testing/http';
import {
  METRICS,
  PRESETS,
  RESULT,
  SAVED,
  controlledJob,
  screenSize,
} from '../../../testing/screener-fixtures';
import { ScreenerPage } from './screener.page';
import { DataCoverageService } from '../../shared/ui/data-plan-note';

/** The text a screen reader reads: the aria-label, or the text without aria-hidden parts. */
function spoken(node: Element): string {
  const label = node.getAttribute('aria-label');
  if (label) return label;
  const copy = node.cloneNode(true) as Element;
  copy.querySelectorAll('[aria-hidden="true"]').forEach((n) => n.remove());
  return (copy.textContent ?? '').replace(/\s+/g, ' ').trim();
}

const WATCHLIST = {
  id: 'wl_1',
  name: 'Income',
  tickers: ['KO.US'],
  created_at: '2026-09-01T00:00:00Z',
  updated_at: '2026-09-01T00:00:00Z',
};

describe('ScreenerPage', () => {
  let http: HttpTestingController;
  const confirm = vi.fn();
  let job = controlledJob('job_1');
  const track = vi.fn(() => job.handle);

  /** Paid data kinds the lake lacks; empty means everything is stored. */
  const missing = new Set<string>();

  beforeEach(async () => {
    missing.clear();
    confirm.mockReset();
    job = controlledJob('job_1');
    track.mockClear();
    TestBed.configureTestingModule({
      providers: [
        { provide: DataCoverageService, useValue: { has: (k: string) => !missing.has(k) } },
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ConfirmService, useValue: { confirm } },
        { provide: JobsService, useValue: { track } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush(TRADER);
    await loading;
  });

  afterEach(() => http.verify());

  async function settle(fixture: ComponentFixture<unknown>) {
    await tick();
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
  }

  async function render(screens = [SAVED], watchlists = [WATCHLIST], alerts: object[] = []) {
    const fixture = TestBed.createComponent(ScreenerPage);
    fixture.detectChanges();
    (await nextRequest(http, '/api/screener/metrics')).flush(METRICS);
    (await nextRequest(http, '/api/screener/screens')).flush(page(screens));
    (await nextRequest(http, '/api/screener/presets')).flush(PRESETS);
    (await nextRequest(http, '/api/universes')).flush(
      page([{ id: 'sp500', name: 'S&P 500', kind: 'index', spec: {} }]),
    );
    (await nextRequest(http, '/api/watchlists')).flush(page(watchlists));
    await settle(fixture);
    // the screen alerts panel under your screens (roadmap 23.17)
    (await nextRequest(http, '/api/screener/alerts')).flush(page(alerts));
    (await nextRequest(http, '/api/screener/alerts/events')).flush(page([]));
    await settle(fixture);
    return fixture;
  }

  function el(fixture: ComponentFixture<unknown>): HTMLElement {
    return fixture.nativeElement as HTMLElement;
  }

  /** A saved screen pill's button, found by its accessible name. */
  function labelled(root: HTMLElement, name: string): HTMLButtonElement {
    const b = [...root.querySelectorAll('button')].find((x) => spoken(x).startsWith(name));
    if (!b) throw new Error(`no "${name}" button`);
    return b;
  }

  function button(root: HTMLElement, text: string): HTMLButtonElement {
    const b = [...root.querySelectorAll('button')].find((x) => x.textContent?.trim() === text);
    if (!b) throw new Error(`no "${text}" button`);
    return b;
  }

  function type(root: HTMLElement, selector: string, value: string, event = 'input') {
    const input = root.querySelector<HTMLInputElement | HTMLSelectElement>(selector);
    if (!input) throw new Error(`no ${selector}`);
    input.value = value;
    input.dispatchEvent(new Event(event));
  }

  it('builds a filter, runs the screen and shows the matches', async () => {
    const fixture = await render();
    const root = el(fixture);
    type(root, '#sc-universe', 'sp500', 'change');
    button(root, 'Add a filter').click();
    fixture.detectChanges();
    const select = root.querySelector<HTMLSelectElement>('select[id^="sc-f-metric-"]')!;
    select.value = 'dividend_yield';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(root.textContent).toContain('In percent: 8 means 8%.');
    type(root, 'input[id^="sc-f-min-"]', '3');
    type(root, '#sc-sort', 'dividend_yield', 'change');
    fixture.detectChanges();
    button(root, 'Run screen').click();
    const size = await nextRequest(http, '/api/screener/size', 'POST');
    expect(size.request.body.spec.universe_id).toBe('sp500');
    size.flush(screenSize(120));
    const req = await nextRequest(http, '/api/screener/run', 'POST');
    expect(req.request.body).toEqual({
      as_of: null,
      spec: {
        universe_id: 'sp500',
        filters: [{ metric: 'dividend_yield', min: 0.03, max: null }],
        sort_by: 'dividend_yield',
        descending: true,
        limit: 50,
      },
    });
    req.flush(RESULT);
    await settle(fixture);
    expect(root.textContent).toContain('2 matches out of 120, on 2026-09-25.');
    expect(root.querySelector('a[href="/charts/KO.US"]')).not.toBeNull();
    const cells = [...root.querySelectorAll('td')].map((td) => td.textContent?.trim());
    expect(cells).toContain('3.1%');
    expect(cells).toContain('$62.50');
    // REQ-UNIV-XC-7: a phone card keeps the sort metric beside the ticker.
    const figures = [...root.querySelectorAll('td.cell-figure')];
    expect(new Set(figures.map((td) => td.getAttribute('data-label')))).toEqual(
      new Set(['Dividend yield']),
    );
  });

  it('brings the matches into view after a run below desktop', async () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    const fixture = await render();
    const root = el(fixture);
    const scroll = vi.fn();
    root.querySelector<HTMLElement>('.results')!.scrollIntoView = scroll;
    type(root, '#sc-universe', 'sp500', 'change');
    fixture.detectChanges();
    button(root, 'Run screen').click();
    (await nextRequest(http, '/api/screener/size', 'POST')).flush(screenSize(120));
    (await nextRequest(http, '/api/screener/run', 'POST')).flush(RESULT);
    await settle(fixture);
    expect(scroll).toHaveBeenCalledWith({ block: 'start' });
    vi.unstubAllGlobals();
  });

  it('greys out fundamentals that need a data plan, with no separate warning', async () => {
    missing.add('fundamentals');
    const fixture = await render();
    const root = el(fixture);
    expect(root.textContent).not.toContain('Needs a data plan');
    const sort = root.querySelector<HTMLSelectElement>('#sc-sort')!;
    const pe = [...sort.options].find((o) => o.value === 'pe_ratio')!;
    expect(pe.disabled).toBe(true);
    expect(pe.textContent?.trim()).toBe('P/E (needs a data plan)');
    button(root, 'Add a filter').click();
    fixture.detectChanges();
    const metric = root.querySelector<HTMLSelectElement>('select[id^="sc-f-metric-"]')!;
    const dy = [...metric.options].find((o) => o.value === 'dividend_yield')!;
    expect(dy.disabled).toBe(true);
    expect(dy.textContent?.trim()).toBe('Dividend yield (needs a data plan)');
    expect([...metric.options].find((o) => o.value === 'price')!.disabled).toBe(false);
  });

  it('says what is wrong and runs nothing', async () => {
    const fixture = await render();
    const root = el(fixture);
    button(root, 'Add a filter').click();
    fixture.detectChanges();
    button(root, 'Run screen').click();
    fixture.detectChanges();
    expect(root.querySelector('.errors')?.textContent).toContain('Pick a metric for each filter');
    await tick(5);
    http.expectNone((r) => r.url === '/api/screener/run');
    http.expectNone((r) => r.url === '/api/screener/size');
  });

  it('runs a large screen as a background job with progress', async () => {
    const fixture = await render();
    const root = el(fixture);
    button(root, 'Run screen').click();
    (await nextRequest(http, '/api/screener/size', 'POST')).flush(
      screenSize(4200, { use_job: true }),
    );
    const submit = await nextRequest(http, '/api/screener/jobs', 'POST');
    expect(submit.request.body).toEqual({ as_of: null, spec: { limit: 50 } });
    submit.flush({ id: 'job_1', kind: 'screen_run', status: 'queued', progress: 0 });
    await settle(fixture);
    expect(track).toHaveBeenCalledWith('job_1', expect.anything());
    expect(root.textContent).toContain('4,200 candidates');
    job.step(0.5, 'metric price (1 of 2)');
    fixture.detectChanges();
    const bar = root.querySelector<HTMLProgressElement>('progress');
    expect(bar?.value).toBe(0.5);
    expect(root.textContent).toContain('metric price (1 of 2)');
    expect(button(root, 'Cancel')).toBeTruthy();
    http.expectNone((r) => r.url === '/api/screener/run');
    job.end('succeeded');
    (await nextRequest(http, '/api/screener/jobs/job_1/result')).flush(RESULT);
    await settle(fixture);
    expect(root.textContent).toContain('2 matches out of 120, on 2026-09-25.');
    expect(root.querySelector('progress')).toBeNull();
  });

  it('runs a small but slow screen as a job when the server asks for it', async () => {
    const fixture = await render();
    const root = el(fixture);
    button(root, 'Run screen').click();
    (await nextRequest(http, '/api/screener/size', 'POST')).flush(screenSize(120));
    (await nextRequest(http, '/api/screener/run', 'POST')).flush(
      { status: 409, code: 'needs_job', detail: 'Run it as a background job.' },
      { status: 409, statusText: 'Conflict' },
    );
    (await nextRequest(http, '/api/screener/jobs', 'POST')).flush({
      id: 'job_1',
      kind: 'screen_run',
      status: 'queued',
      progress: 0,
    });
    await settle(fixture);
    job.end('succeeded');
    (await nextRequest(http, '/api/screener/jobs/job_1/result')).flush(RESULT);
    await settle(fixture);
    expect(root.textContent).toContain('2 matches out of 120, on 2026-09-25.');
  });

  it('cancels a running screen job', async () => {
    const fixture = await render();
    const root = el(fixture);
    button(root, 'Run screen').click();
    (await nextRequest(http, '/api/screener/size', 'POST')).flush(
      screenSize(4200, { use_job: true }),
    );
    (await nextRequest(http, '/api/screener/jobs', 'POST')).flush({
      id: 'job_1',
      kind: 'screen_run',
      status: 'queued',
      progress: 0,
    });
    await settle(fixture);
    job.step(0.2, 'metric price (1 of 2)');
    fixture.detectChanges();
    button(root, 'Cancel').click();
    (await nextRequest(http, '/api/jobs/job_1/cancel', 'POST')).flush({
      id: 'job_1',
      status: 'cancelled',
    });
    job.end('cancelled');
    await settle(fixture);
    http.expectNone((r) => r.url === '/api/screener/jobs/job_1/result');
    expect(root.textContent).toContain('Run a screen to see matches');
  });

  it('explains the candidate cap and runs nothing over it', async () => {
    const fixture = await render();
    const root = el(fixture);
    button(root, 'Run screen').click();
    (await nextRequest(http, '/api/screener/size', 'POST')).flush(
      screenSize(25000, { over_cap: true }),
    );
    await settle(fixture);
    const alert = root.querySelector('.results [role=alert]');
    expect(alert?.textContent).toContain('25,000 candidates');
    expect(alert?.textContent).toContain('10,000');
    expect(alert?.textContent).toContain('Narrow it');
    http.expectNone((r) => r.url === '/api/screener/run' || r.url === '/api/screener/jobs');
  });

  it('offers the preset screens first to someone with none saved, and opens one to edit', async () => {
    const fixture = await render([]);
    const root = el(fixture);
    const list = root.querySelector('ul.presets');
    expect(list?.getAttribute('aria-label')).toBe('Preset screens');
    expect(list?.textContent).toContain('Value');
    expect(list?.textContent).toContain('priced low against their earnings');
    labelled(root, 'Momentum').click();
    await settle(fixture);
    // An editable new screen named after the preset: nothing is saved yet.
    expect(root.querySelector<HTMLInputElement>('#sc-name')!.value).toBe('Momentum');
    expect(labelled(root, 'Momentum').getAttribute('aria-pressed')).toBe('true');
    expect(root.querySelector('#screen-title')?.textContent).toContain('New screen');
    button(root, 'Run screen').click();
    const sized = await nextRequest(http, '/api/screener/size', 'POST');
    expect(sized.request.body.spec).toEqual(
      expect.objectContaining({
        filters: [{ metric: 'return_12m', min: 0.1, max: null }],
        sort_by: 'return_12m',
        limit: 50,
      }),
    );
    sized.flush(screenSize(120));
    (await nextRequest(http, '/api/screener/run', 'POST')).flush(RESULT);
    await settle(fixture);
  });

  it('holds the builder until the saved screens and presets have their height', async () => {
    const fixture = TestBed.createComponent(ScreenerPage);
    const root = el(fixture);
    fixture.detectChanges();
    (await nextRequest(http, '/api/screener/metrics')).flush(METRICS);
    (await nextRequest(http, '/api/screener/screens')).flush(page([]));
    const presets = await nextRequest(http, '/api/screener/presets');
    (await nextRequest(http, '/api/universes')).flush(page([]));
    (await nextRequest(http, '/api/watchlists')).flush(page([]));
    await settle(fixture);
    // The preset list would push the builder down when it comes.
    expect(root.querySelector('.layout')).toBeNull();
    expect(root.querySelector('.saved app-loading-state')).not.toBeNull();
    // Without presets the page still works.
    presets.flush({ title: 'Down', status: 500 }, { status: 500, statusText: 'Down' });
    await settle(fixture);
    http.match((r) => r.url.startsWith('/api/screener/alerts')).forEach((r) => r.flush(page([])));
    await settle(fixture);
    expect(root.querySelector('.layout')).not.toBeNull();
    expect(root.textContent).toContain('No screens yet');
  });

  it('keeps the presets as a quieter second row once screens are saved', async () => {
    const fixture = await render();
    const root = el(fixture);
    expect(root.querySelector('ul.presets')).toBeNull();
    const row = root.querySelector('.preset-line');
    expect(row?.textContent).toContain('Or start from');
    expect(row?.querySelectorAll('button').length).toBe(PRESETS.length);
  });

  it('saves a new screen, then saves changes to it', async () => {
    const fixture = await render([]);
    const root = el(fixture);
    expect(root.textContent).toContain('No screens yet');
    type(root, '#sc-name', 'Cheap payers');
    fixture.detectChanges();
    button(root, 'Save screen').click();
    const create = await nextRequest(http, '/api/screener/screens', 'POST');
    expect(create.request.body).toEqual({ name: 'Cheap payers', spec: { limit: 50 } });
    create.flush({ ...SAVED, spec: { limit: 50 } });
    (await nextRequest(http, '/api/screener/screens')).flush(page([SAVED]));
    await settle(fixture);
    expect(root.querySelector('#screen-title')?.textContent).toContain('Cheap payers');
    // Nothing changed yet.
    expect(button(root, 'Save changes').disabled).toBe(true);

    type(root, '#sc-limit', '10');
    fixture.detectChanges();
    expect(root.textContent).toContain('Changed');
    button(root, 'Save changes').click();
    const update = await nextRequest(http, '/api/screener/screens/scr_1', 'PATCH');
    expect(update.request.body).toEqual({ name: 'Cheap payers', spec: { limit: 10 } });
    update.flush({ ...SAVED, spec: { limit: 10 } });
    (await nextRequest(http, '/api/screener/screens')).flush(page([SAVED]));
    await settle(fixture);
  });

  it('shows the day a saved screen changed as visible text (old screener.page.html:322)', async () => {
    const root = el(await render());
    const pill = labelled(root, 'Open Cheap payers');
    const when = `Changed ${formatDate(SAVED.updated_at)}`;
    expect(pill.querySelector('.pill-when')?.textContent?.trim()).toBe(when);
    expect(pill.getAttribute('aria-label')).toBeNull();
    expect(spoken(pill)).toBe(`Open Cheap payers, changed ${formatDate(SAVED.updated_at)}`);
  });

  it('opens a saved screen into the form', async () => {
    const fixture = await render();
    const root = el(fixture);
    labelled(root, 'Open Cheap payers').click();
    (await nextRequest(http, '/api/screener/screens/scr_1')).flush(SAVED);
    await settle(fixture);
    expect(root.querySelector<HTMLInputElement>('#sc-name')!.value).toBe('Cheap payers');
    expect(root.querySelector<HTMLInputElement>('input[id^="sc-f-min-"]')!.value).toBe('4');
    expect(button(root, 'Save changes').disabled).toBe(true);
  });

  it('opens a saved screen only once the metrics are known (percent bounds)', async () => {
    const fixture = TestBed.createComponent(ScreenerPage);
    fixture.detectChanges();
    const metrics = await nextRequest(http, '/api/screener/metrics');
    (await nextRequest(http, '/api/screener/screens')).flush(page([SAVED]));
    (await nextRequest(http, '/api/screener/presets')).flush(PRESETS);
    (await nextRequest(http, '/api/universes')).flush(page([]));
    (await nextRequest(http, '/api/watchlists')).flush(page([]));
    await settle(fixture);
    http.match((r) => r.url.startsWith('/api/screener/alerts')).forEach((r) => r.flush(page([])));
    await settle(fixture);
    // Without the units a stored 4% would read as 0.04 and save back as 0.0004.
    expect(labelled(el(fixture), 'Open Cheap payers').disabled).toBe(true);
    metrics.flush(METRICS);
    await settle(fixture);
    expect(labelled(el(fixture), 'Open Cheap payers').disabled).toBe(false);
  });

  it('says so when a saved screen cannot be opened', async () => {
    const fixture = await render();
    const root = el(fixture);
    const error = vi.spyOn(TestBed.inject(ToastService), 'error');
    labelled(root, 'Open Cheap payers').click();
    (await nextRequest(http, '/api/screener/screens/scr_1')).flush(
      { title: 'Not found', status: 404, detail: 'No such screen' },
      { status: 404, statusText: 'Not Found' },
    );
    await settle(fixture);
    expect(error).toHaveBeenCalledWith(
      expect.stringContaining('No such screen'),
      expect.anything(),
    );
  });

  it('deletes a screen after asking', async () => {
    const fixture = await render();
    const root = el(fixture);
    confirm.mockResolvedValueOnce(false);
    labelled(root, 'Delete Cheap payers').click();
    await tick();
    http.expectNone((r) => r.method === 'DELETE');

    confirm.mockResolvedValueOnce(true);
    labelled(root, 'Delete Cheap payers').click();
    await tick();
    expect(confirm).toHaveBeenLastCalledWith(
      expect.objectContaining({ confirmLabel: 'Delete screen', tone: 'danger' }),
    );
    (await nextRequest(http, '/api/screener/screens/scr_1', 'DELETE')).flush(null, {
      status: 204,
      statusText: 'No Content',
    });
    (await nextRequest(http, '/api/screener/screens')).flush(page([]));
    await settle(fixture);
    expect(root.textContent).toContain('No screens yet');

    // Undo puts the screen and its alert back (REQ-UX-SAFE-9).
    void TestBed.inject(ToastService).toasts().at(-1)!.action!.run!();
    (await nextRequest(http, '/api/screener/screens/scr_1/restore', 'POST')).flush(SAVED);
    (await nextRequest(http, '/api/screener/screens')).flush(page([SAVED]));
    await settle(fixture);
    for (const r of http.match(() => true)) r.flush(page([]));
    expect(root.textContent).toContain('Cheap payers');
  });

  it('says the alert goes too when the screen has one', async () => {
    const alert = { screen_id: 'scr_1', cadence: 'daily', weekday: null, enabled: true };
    const fixture = await render([SAVED], [WATCHLIST], [alert]);
    const root = el(fixture);
    confirm.mockResolvedValueOnce(false);
    labelled(root, 'Delete Cheap payers').click();
    await tick();
    expect(confirm).toHaveBeenLastCalledWith(
      expect.objectContaining({ message: expect.stringContaining('its alert go') }),
    );
    http.expectNone((r) => r.method === 'DELETE');
  });

  it('saves the screen as a snapshot universe, with the survivorship warning', async () => {
    const fixture = await render();
    const root = el(fixture);
    type(root, '#sc-name', 'Cheap payers');
    fixture.detectChanges();
    button(root, 'Save as a universe').click();
    await settle(fixture);
    const dialog = root.querySelector('dialog')!;
    expect(dialog.querySelector<HTMLInputElement>('#su-id')!.value).toBe('cheap-payers');
    // Rule mode by default, from a year ago.
    expect(dialog.querySelector('#su-start')).not.toBeNull();
    const snapshot = [...dialog.querySelectorAll<HTMLButtonElement>('[role=radio]')].find((b) =>
      b.textContent?.includes("Today's matches"),
    )!;
    snapshot.click();
    fixture.detectChanges();
    expect(dialog.textContent).toContain('Backtests look too good.');
    expect(dialog.querySelector('#su-start')).toBeNull();
    button(dialog as HTMLElement, 'Save universe').click();
    const req = await nextRequest(http, '/api/screener/universes', 'POST');
    expect(req.request.body).toEqual({
      universe_id: 'cheap-payers',
      name: 'Cheap payers',
      mode: 'snapshot',
      spec: { limit: 50 },
    });
    req.flush({
      universe: { id: 'cheap-payers', name: 'Cheap payers', kind: 'list', spec: {} },
      refresh_job: null,
      warnings: ['A snapshot has survivorship bias.'],
    });
    await settle(fixture);
    const saved = root.querySelector('section.universe')!;
    expect(saved.textContent).toContain('Cheap payers');
    expect(saved.textContent).toContain('A snapshot has survivorship bias.');
    // The saved universe links to its own page.
    expect(saved.querySelector('a[href="/universes/cheap-payers"]')?.textContent).toContain(
      'Open the universe',
    );
    expect(root.querySelector('a[href="/universes"]')).not.toBeNull();
    const lab = saved.querySelector<HTMLAnchorElement>('a[href^="/lab"]')!;
    expect(lab.getAttribute('href')).toBe('/lab?universe=cheap-payers');
  });

  it('sends a rule universe by the saved screen when it is unchanged', async () => {
    const fixture = await render();
    const root = el(fixture);
    labelled(root, 'Open Cheap payers').click();
    (await nextRequest(http, '/api/screener/screens/scr_1')).flush(SAVED);
    await settle(fixture);
    button(root, 'Save as a universe').click();
    await settle(fixture);
    const dialog = root.querySelector('dialog') as HTMLElement;
    type(dialog, '#su-start', '2025-01-02', 'change');
    button(dialog, 'Save universe').click();
    const req = await nextRequest(http, '/api/screener/universes', 'POST');
    expect(req.request.body).toEqual({
      universe_id: 'cheap-payers',
      name: 'Cheap payers',
      mode: 'rule',
      screen_id: 'scr_1',
      start: '2025-01-02',
      rebalance: 'monthly',
    });
    req.flush(problem(409, 'universe cheap-payers exists'), {
      status: 409,
      statusText: 'Conflict',
    });
    await settle(fixture);
    // The dialog stays open and says why, where the trader is looking.
    expect(dialog.querySelector('[role=alert]')?.textContent).toContain('exists');
    // Silent: no toast repeats it.
    const errors = TestBed.inject(ToastService)
      .toasts()
      .filter((t) => t.tone === 'error');
    expect(errors).toEqual([]);
  });

  it('opens the saved screen a link names', async () => {
    const fixture = TestBed.createComponent(ScreenerPage);
    fixture.componentRef.setInput('screen', SAVED.id);
    fixture.detectChanges();
    (await nextRequest(http, '/api/screener/metrics')).flush(METRICS);
    (await nextRequest(http, '/api/screener/screens')).flush(page([SAVED]));
    (await nextRequest(http, '/api/screener/presets')).flush(PRESETS);
    (await nextRequest(http, '/api/universes')).flush(page([]));
    (await nextRequest(http, '/api/watchlists')).flush(page([]));
    await settle(fixture);
    (await nextRequest(http, `/api/screener/screens/${SAVED.id}`)).flush(SAVED);
    (await nextRequest(http, '/api/screener/alerts')).flush(page([]));
    (await nextRequest(http, '/api/screener/alerts/events')).flush(page([]));
    await settle(fixture);
    expect(labelled(el(fixture), `Open ${SAVED.name}`).getAttribute('aria-pressed')).toBe('true');
  });

  async function runWith(fixture: ComponentFixture<unknown>, result: object) {
    const root = el(fixture);
    button(root, 'Run screen').click();
    (await nextRequest(http, '/api/screener/size', 'POST')).flush(screenSize(120));
    (await nextRequest(http, '/api/screener/run', 'POST')).flush(result);
    await settle(fixture);
    return root;
  }

  it('downloads the matches as CSV with formula cells escaped (REQ-UNIV-SCR-18)', async () => {
    const fixture = await render();
    const saved: { name: string; text: Promise<string> }[] = [];
    const create = vi.spyOn(URL, 'createObjectURL').mockImplementation((blob) => {
      saved.push({ name: '', text: (blob as Blob).text() });
      return 'blob:x';
    });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      saved[saved.length - 1].name = this.download;
    });
    const root = await runWith(fixture, {
      ...RESULT,
      rows: [{ ...RESULT.rows[0], name: '=cmd()' }, RESULT.rows[1]],
    });
    button(root, 'Download CSV').click();
    expect(saved).toHaveLength(1);
    expect(saved[0].name).toBe('stonks-screen-matches-2026-09-25.csv');
    const text = await saved[0].text;
    expect(text.split('\r\n')[0]).toBe('Ticker,Name,Sector,Exchange,Currency,Dividend yield,Price');
    expect(text).toContain(`KO.US,"'=cmd()",Consumer Staples,US,USD,0.031,62.5`);
    create.mockRestore();
    click.mockRestore();
  });

  it('adds picked matches, or all of them, to a watchlist (REQ-UNIV-SCR-19)', async () => {
    const fixture = await render();
    const root = await runWith(fixture, RESULT);
    type(root, '#sc-watchlist', 'wl_1', 'change');
    fixture.detectChanges();
    expect(button(root, 'Add 0 picked').disabled).toBe(true);
    const pick = root.querySelector<HTMLInputElement>('input[aria-label="Pick T.US"]')!;
    pick.checked = true;
    pick.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    button(root, 'Add 1 picked').click();
    const one = await nextRequest(http, '/api/watchlists/wl_1/tickers', 'POST');
    expect(one.request.body).toEqual({ tickers: ['T.US'] });
    one.flush({ watchlist: { ...WATCHLIST, tickers: ['KO.US', 'T.US'] }, added: 1 });
    await settle(fixture);
    button(root, 'Add all 2').click();
    const all = await nextRequest(http, '/api/watchlists/wl_1/tickers', 'POST');
    expect(all.request.body).toEqual({ tickers: ['KO.US', 'T.US'] });
    all.flush({ watchlist: { ...WATCHLIST, tickers: ['KO.US', 'T.US'] }, added: 0 });
    await settle(fixture);
  });

  it('offers to make a watchlist when there is none', async () => {
    const fixture = await render([SAVED], []);
    const root = await runWith(fixture, RESULT);
    expect(root.querySelector('#sc-watchlist')).toBeNull();
    expect(root.textContent).toContain('Make a watchlist to keep matches');
  });

  it('says which filter removed the most when nothing matched (REQ-UNIV-SCR-25)', async () => {
    const fixture = await render();
    const root = await runWith(fixture, {
      ...RESULT,
      matched: 0,
      rows: [],
      filter_drops: [
        { metric: 'dividend_yield', removed: 110 },
        { metric: 'price', removed: 4 },
      ],
    });
    expect(root.textContent).toContain(
      'The filter on Dividend yield removes the most: 110 of 120 candidates on its own.',
    );
    const none = await runWith(fixture, { ...RESULT, candidates: 0, matched: 0, rows: [] });
    expect(none.textContent).toContain('Nothing fits the starting rules on this date.');
  });

  it('shows loading, then an error with a retry (REQ-UNIV-XC-11)', async () => {
    const fixture = TestBed.createComponent(ScreenerPage);
    fixture.detectChanges();
    const root = el(fixture);
    const metrics = await nextRequest(http, '/api/screener/metrics');
    fixture.detectChanges();
    expect(root.querySelector('app-loading-state')).not.toBeNull();
    metrics.flush({ detail: 'down' }, { status: 500, statusText: 'x' });
    (await nextRequest(http, '/api/screener/screens')).flush(page([SAVED]));
    (await nextRequest(http, '/api/screener/presets')).flush(PRESETS);
    (await nextRequest(http, '/api/universes')).flush(page([]));
    (await nextRequest(http, '/api/watchlists')).flush(page([WATCHLIST]));
    await settle(fixture);
    expect(root.querySelector('app-error-state')).not.toBeNull();
    http.match(() => true).forEach((r) => r.flush(page([])));
    [...root.querySelectorAll<HTMLButtonElement>('app-error-state button')]
      .find((b) => b.textContent?.includes('Try again'))!
      .click();
    (await nextRequest(http, '/api/screener/metrics')).flush(METRICS);
    await settle(fixture);
    http.match(() => true).forEach((r) => r.flush(page([])));
    await settle(fixture);
    expect(root.querySelector('app-error-state')).toBeNull();
    expect(button(root, 'Run screen')).toBeTruthy();
  });

  it('names the matches whose money values are missing (REQ-UNIV-XC-11)', async () => {
    const fixture = await render();
    const root = await runWith(fixture, { ...RESULT, fx_missing: ['VOD.LSE'] });
    expect(root.textContent).toContain(
      'No FX rate for 1 ticker, so its money values are left out: VOD.LSE',
    );
  });

  it('says what its dates mean (REQ-UNIV-XC-12)', async () => {
    const fixture = await render();
    expect(el(fixture).querySelector('#sc-asof-hint')?.textContent).toContain(
      'Empty means today in UTC.',
    );
    const root = await runWith(fixture, RESULT);
    expect(root.querySelector('.freshness')?.textContent).toContain(
      "Days are the exchange's own dates.",
    );
  });

  it('says how fresh the data is and warns when it is old (REQ-UNIV-SCR-14)', async () => {
    const fixture = await render();
    const root = await runWith(fixture, {
      ...RESULT,
      last_bar_date: '2026-09-18',
      last_statement_date: '2026-06-30',
      last_session: '2026-09-25',
      stale: ['bars'],
    });
    expect(root.textContent).toContain(`Prices to ${formatDate('2026-09-18')}.`);
    expect(root.textContent).toContain(`Company figures to ${formatDate('2026-06-30')}.`);
    expect(root.textContent).toContain(
      `before the last closed session on ${formatDate('2026-09-25')}`,
    );
  });

  it('reads the range of a picked metric once the form rests (REQ-UNIV-SCR-20)', async () => {
    const fixture = await render();
    const root = el(fixture);
    button(root, 'Add a filter').click();
    fixture.detectChanges();
    type(root, 'select[id^="sc-f-metric-"]', 'dividend_yield', 'change');
    fixture.detectChanges();
    type(root, 'input[id^="sc-f-min-"]', '3');
    fixture.detectChanges();
    await new Promise((done) => setTimeout(done, 700));
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/screener/ranges', 'POST');
    // Where to look only: a bound typed here never narrows the range.
    expect(req.request.body).toEqual({ spec: {}, as_of: null, metrics: ['dividend_yield'] });
    req.flush({
      as_of: '2026-09-25',
      candidates: 120,
      base_currency: 'USD',
      ranges: [{ metric: 'dividend_yield', min: 0, max: 0.124, count: 118 }],
    });
    await settle(fixture);
    expect(root.querySelector('.range')?.textContent).toBe(
      'Lowest 0.0%, highest 12.4%, across 118 names.',
    );
    // Another bound asks for nothing new.
    type(root, 'input[id^="sc-f-min-"]', '4');
    fixture.detectChanges();
    await new Promise((done) => setTimeout(done, 700));
    fixture.detectChanges();
    http.expectNone((r) => r.url.includes('/api/screener/ranges'));
  });
});
