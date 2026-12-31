import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { TRADER, VIEWER } from '../../../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../../../testing/http';
import { lockboxView } from '../../../../../testing/lab-fixtures';
import type { FactorBenchView, Job } from '../../../../api/models';
import { provideApi } from '../../../../api/provide-api';
import { SessionService } from '../../../../core/auth/session.service';
import { activeLanguage } from '../../../../core/i18n/language';
import { JOB_FETCH, JOB_POLL_MS } from '../../../../core/jobs/jobs.service';
import { BENCH, FACTOR_CATALOG } from '../factor-test-fixtures';
import { FactorBenchPage } from './factor-bench.page';

const job = (id: string, kind: string, over: Partial<Job> = {}): Job => ({
  id,
  kind,
  status: 'succeeded',
  progress: 1,
  params: {},
  created_at: '2026-03-10T08:00:00Z',
  ...over,
});

describe('FactorBenchPage', () => {
  let fixture: ComponentFixture<FactorBenchPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let sent: unknown;
  let view: FactorBenchView;
  let earlier: ReturnType<typeof job>[];
  let broken: string[];

  beforeEach(() => {
    sent = null;
    view = BENCH;
    earlier = [];
    broken = [];
  });

  async function open(id?: string, who = TRADER): Promise<void> {
    TestBed.configureTestingModule({
      imports: [FactorBenchPage],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: JOB_FETCH, useValue: () => Promise.reject(new Error('no stream')) },
        { provide: JOB_POLL_MS, useValue: 1 },
      ],
    });
    vi.spyOn(TestBed.inject(Router), 'navigate').mockImplementation((_, extras) => {
      fixture.componentRef.setInput('job', extras?.queryParams?.['job']);
      return Promise.resolve(true);
    });
    controller = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(who);
    await loading;
    fixture = TestBed.createComponent(FactorBenchPage);
    if (id) fixture.componentRef.setInput('job', id);
    el = fixture.nativeElement;
    document.body.append(el);
    fixture.detectChanges();
    await settle();
  }

  afterEach(() => {
    activeLanguage.set('en');
    el.remove();
    controller.verify();
  });

  function respond(req: TestRequest): void {
    const { method, body } = req.request;
    const path = new URL(req.request.url, 'http://localhost').pathname;
    switch (`${method} ${path}`) {
      case 'GET /api/factors':
        if (broken.includes('factors'))
          return req.flush(null, { status: 500, statusText: 'Error' });
        return req.flush(FACTOR_CATALOG);
      case 'GET /api/universes':
        return req.flush(page([{ id: 'sp40', kind: 'list', name: 'Forty', spec: {} }]));
      case 'GET /api/watchlists':
        return req.flush(page([]));
      case 'GET /api/lab/lockbox':
        return req.flush(lockboxView());
      case 'GET /api/jobs':
        if (broken.includes('jobs')) return req.flush(null, { status: 500, statusText: 'Error' });
        return req.flush(page(earlier));
      case 'POST /api/factors/bench':
        sent = body;
        return req.flush(job('fb-1', 'factor_bench', { status: 'queued', progress: 0 }));
      case 'GET /api/jobs/fb-1':
        return req.flush(job('fb-1', 'factor_bench'));
      case 'GET /api/factors/bench/fb-1/result':
        return req.flush(view);
    }
    throw new Error(`unexpected ${method} ${path}`);
  }

  async function settle(rounds = 10): Promise<void> {
    for (let i = 0; i < rounds; i++) {
      controller.match(() => true).forEach(respond);
      await tick(5);
      fixture.detectChanges();
    }
  }

  function button(text: string): HTMLButtonElement {
    const found = [...el.querySelectorAll('button')].find((b) => b.textContent?.includes(text));
    if (!found) throw new Error(`no button "${text}"`);
    return found;
  }

  const names = () =>
    [...el.querySelectorAll('app-bench-result tbody tr:not(.detail-row) td:first-child')].map(
      (td) => td.textContent!.trim(),
    );
  const headers = () =>
    [...el.querySelectorAll('app-bench-result thead th')].map((th) => th.textContent!.trim());

  it('says how many tries it costs, asks for names, then compares and shows the result', async () => {
    await open();
    expect(el.textContent).toContain('It counts as 2 tries, one for each factor.');
    button('Compare the factors').click();
    await settle();
    expect(sent).toBeNull();
    expect(el.textContent).toContain('Pick a universe.');

    const select = el.querySelector<HTMLSelectElement>('#fb-universe')!;
    select.value = 'sp40';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    button('Compare the factors').click();
    await settle();
    expect(sent).toMatchObject({ universe_id: 'sp40', horizon: 21, horizons: [1, 5, 21, 63] });
    // the window ends before the days kept for the last test
    expect((sent as { end: string }).end < lockboxView().start!).toBe(true);
    expect(el.textContent).toContain('1 of 5 factors worked on these names.');
    expect(document.activeElement?.id).toBe('fb-result-title');
  });

  it('shows each factor by look-ahead, by year and after costs', async () => {
    await open('fb-1');
    expect(names()[0]).toContain('Twelve-month return');
    expect(names().at(-1)).toContain('$close / Ref($close, 7) - 1');
    expect(headers().join('|')).toMatch(/1 day.*1 week.*1 month.*tested.*3 months/s);
    expect(el.querySelector('app-bench-result tbody tr')!.textContent).toContain('+0.062');

    button('Year by year').click();
    fixture.detectChanges();
    expect(headers().join('|')).toMatch(/2023.*2024/s);

    button('After costs').click();
    fixture.detectChanges();
    const first = el.querySelector('app-bench-result tbody tr')!.textContent!;
    expect(first).toContain('+14.0%');
    expect(first).toContain('+10.9%');
  });

  it('filters by what happened and links only factors of the library', async () => {
    await open('fb-1');
    expect(el.querySelector('a[href="/lab/factors/mom_12_1"]')).not.toBeNull();
    expect(el.querySelector('a[href="/lab/factors/f_own"]')).toBeNull();
    button('No sign it works').click();
    fixture.detectChanges();
    expect(names().length).toBe(2);
    button('Worked backwards').click();
    fixture.detectChanges();
    expect(names()[0]).toContain('Sixty-day volatility');
  });

  it('names the factors that make the same bet, the window kept back and the tries', async () => {
    await open('fb-1');
    const alike = el.querySelector('section[aria-labelledby="fb-alike-title"]')!;
    expect(alike.querySelector('.lead-name')!.textContent).toContain('Twelve-month return');
    expect(alike.querySelector('.members')!.textContent).toContain('0.84');
    expect(el.textContent).toContain('Later days are kept for the last test.');
    expect(el.textContent).toContain('Factors tried so far by everyone here: 230.');
    expect(el.textContent).not.toContain('These tries were not counted');
  });

  it('warns when the tries were not counted and says when there is too little data', async () => {
    view = { ...BENCH, run_id: null };
    await open('fb-1');
    expect(el.textContent).toContain('These tries were not counted.');
    el.remove();
    TestBed.resetTestingModule();
    view = { ...BENCH, status: 'n/a', note: 'No prices.', rows: [], groups: [] };
    await open('fb-1');
    expect(el.textContent).toContain('Not enough data to compare factors.');
    expect(el.querySelector('app-bench-result app-data-table')).toBeNull();
  });

  it('says in Greek why a factor has no score', async () => {
    await open('fb-1');
    activeLanguage.set('el');
    fixture.detectChanges();
    [...el.querySelectorAll<HTMLButtonElement>('app-bench-result button.row-toggle')]
      .at(-1)!
      .click();
    fixture.detectChanges();
    expect(el.querySelector('app-bench-result tr.detail-row')!.textContent).toContain(
      'Αυτός ο παράγοντας δεν μπόρεσε να υπολογιστεί',
    );
  });

  it('opens an earlier comparison and leaves out the one on screen', async () => {
    const params = { factors: 'classic, setups', universe_id: 'sp40', horizon: 5 };
    earlier = [job('fb-1', 'factor_bench', { params: { ...params } })];
    await open();
    const link = [...el.querySelectorAll('a')].find((a) =>
      a.textContent!.includes('Well-known signals, Chart setups'),
    )!;
    expect(link.getAttribute('href')).toContain('job=fb-1');
    fixture.componentRef.setInput('job', 'fb-1');
    await settle();
    expect(el.textContent).toContain('1 of 5 factors worked');
    expect(el.textContent).not.toContain('Earlier comparisons');
  });

  it('keeps the form when only the earlier comparisons could not be read', async () => {
    broken = ['jobs'];
    await open();
    expect(el.textContent).toContain('Could not load your earlier comparisons');
    expect(button('Compare the factors').disabled).toBe(false);
  });

  it('offers a retry when the factor library fails to load', async () => {
    broken = ['factors'];
    await open();
    expect(el.textContent).toContain('Could not load the factor library');
    broken = [];
    button('Try again').click();
    await settle();
    expect(button('Compare the factors').disabled).toBe(false);
  });

  it('a viewer reads what is missing instead of a button', async () => {
    await open(undefined, VIEWER);
    expect(el.querySelector('app-bench-form button[type=submit]')).toBeNull();
    expect(el.querySelector('app-permission-note')).not.toBeNull();
  });
});
