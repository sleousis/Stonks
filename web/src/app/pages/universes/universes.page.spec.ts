import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import type { MeView, UniverseView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { ADMIN, TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../testing/http';
import { provideFakeDataCoverage } from '../../../testing/fake-data-coverage';
import { setTickers, setUnresolved, tickerChips } from '../../../testing/ticker-field';
import { UniversesPage } from './universes.page';

const UNIVERSES: UniverseView[] = [
  {
    id: 'us-big',
    name: 'US large caps',
    kind: 'rule',
    spec: {},
    member_count: 480,
    refreshed_at: '2026-09-25T06:00:00Z',
    updated_at: '2026-09-26T08:00:00Z',
  },
  { id: 'watch', name: null, kind: 'list', spec: {}, member_count: null, refreshed_at: null },
];

describe('UniversesPage', () => {
  let fixture: ComponentFixture<UniversesPage>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.fn>;
  /** Who is signed in; a describe block can change it in beforeAll. */
  let me: MeView = ADMIN;

  async function settle(): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  function button(text: string): HTMLButtonElement | undefined {
    return [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
  }

  function type(selector: string, value: string, event = 'input'): void {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event(event));
    fixture.detectChanges();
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
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const signingIn = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(me);
    await signingIn;
    fixture = TestBed.createComponent(UniversesPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, '/api/universes')).flush(page(UNIVERSES));
    await settle();
  });

  afterEach(() => http.verify());

  it('lists universes with kind, members and last refresh', () => {
    const list = el.querySelector('[aria-labelledby="list-title"]')!;
    expect(list.querySelector('#list-title .count')?.textContent?.trim()).toBe('2');
    // The strip sums the members and counts the universes behind.
    expect(el.querySelector('.summary-strip')?.textContent).toContain('Need a refresh');
    expect(list.textContent).toContain('Rule');
    expect(list.textContent).toContain('480');
    expect(list.textContent).toContain('Never');
    const link = list.querySelector<HTMLAnchorElement>('a[href="/universes/us-big"]');
    expect(link).not.toBeNull();
    // Changed after its last refresh: the members are behind.
    expect(list.textContent).toContain('Changed since');
    // No lone Data link in the header (F118).
    expect(el.querySelector('app-page-header a[href="/data"]')).toBeNull();
    // The Id column is back and sortable, as before the redesign.
    const id = [...list.querySelectorAll('thead th')].find((th) => th.textContent?.includes('Id'))!;
    expect(id.querySelector('button.sort')).not.toBeNull();
  });

  it('marks a universe whose last refresh failed, next to its last good one', async () => {
    const list = el.querySelector('[aria-labelledby="list-title"]')!;
    expect(list.querySelector('.stale.failed')).toBeNull();
    fixture.componentInstance['universes'].reload();
    fixture.detectChanges();
    const failed = { refresh_failed_at: '2026-09-27T06:00:00Z', refresh_error: 'No answer.' };
    (await nextRequest(http, '/api/universes')).flush(page([{ ...UNIVERSES[0], ...failed }]));
    await settle();
    expect(list.querySelector('.stale.failed')?.textContent).toContain('Last refresh failed');
  });

  it('marks a universe whose members are out of date (REQ-UNIV-SET-26)', async () => {
    const list = el.querySelector('[aria-labelledby="list-title"]')!;
    expect(list.querySelector('.out-of-date')).toBeNull();
    fixture.componentInstance['universes'].reload();
    fixture.detectChanges();
    const old = { ...UNIVERSES[0], updated_at: null, stale: true, stale_reason: 'Not refreshed.' };
    (await nextRequest(http, '/api/universes')).flush(page([old]));
    await settle();
    expect(list.querySelector('.out-of-date')?.textContent).toContain('Out of date');
    // It counts as one that needs a refresh.
    expect(el.querySelector('.summary-strip')?.textContent).toContain(
      'changed, out of date or never filled',
    );
  });

  it('opens New universe as a plain form after a first step picked a kind', () => {
    const page = fixture.componentInstance as unknown as {
      startAs(kind: string): void;
      toggleCreate(): void;
      startKind(): string | null;
    };
    page.startAs('index');
    expect(page.startKind()).toBe('index');
    page.toggleCreate();
    page.toggleCreate();
    expect(page.startKind()).toBeNull();
  });

  it('has loading, error with retry, and a first-time empty state (REQ-UNIV-SET-27)', async () => {
    const page2 = TestBed.createComponent(UniversesPage);
    const el2: HTMLElement = page2.nativeElement;
    page2.detectChanges();
    // Loading: a skeleton in the list's place.
    expect(el2.querySelector('[aria-labelledby="list-title"] app-loading-state')).not.toBeNull();
    (await nextRequest(http, '/api/universes')).flush(
      { title: 'Server error', status: 500, detail: 'The lake is busy.' },
      { status: 500, statusText: 'Server error' },
    );
    for (let i = 0; i < 3; i++) {
      await tick();
      page2.detectChanges();
    }
    const failed = el2.querySelector('[aria-labelledby="list-title"] app-error-state')!;
    expect(failed.textContent).toContain('Could not load universes');
    const retry = [...failed.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('Try again'),
    )!;
    retry.click();
    (await nextRequest(http, '/api/universes')).flush(page([]));
    for (let i = 0; i < 3; i++) {
      await tick();
      page2.detectChanges();
    }
    // Empty, for a first-time user: what a universe is, and two first steps.
    const empty = el2.querySelector('app-empty-state')!;
    expect(empty.textContent).toContain('A universe is the list of tickers');
    const fromScreen = [...empty.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === 'Create from a screen',
    )!;
    const fromIndex = [...empty.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === 'Import an index',
    )!;
    expect(fromIndex).toBeDefined();
    fromScreen.click();
    page2.detectChanges();
    // A screen is a rule universe: the form opens on that kind.
    expect(el2.querySelector<HTMLSelectElement>('#u-kind')!.value).toBe('rule');
    (await nextRequest(http, '/api/screener/metrics')).flush([]);
    page2.destroy();
  });

  it('creates a universe from its fields and opens it', async () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    button('New universe')!.click();
    fixture.detectChanges();
    button('Create universe')!.click();
    fixture.detectChanges();
    expect(el.textContent).toContain('Enter a name.');

    type('#u-name', 'Tech');
    const kind = el.querySelector<HTMLSelectElement>('#u-kind')!;
    kind.value = 'exchange';
    kind.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    // Each kind asks for its own fields; JSON is an advanced option.
    expect(el.querySelector('#u-spec')).toBeNull();
    expect(el.querySelector<HTMLInputElement>('#u-exchange')!.value).toBe('US');
    expect(el.textContent).not.toContain('Spec (JSON)');
    // The exchange picker offers the exchanges our data holds.
    (await nextRequest(http, '/api/universes/exchanges')).flush(
      page([{ exchange: 'LSE', instruments: 12, listed: 10 }]),
    );
    await settle();
    expect(el.querySelector('#u-exchange-options option')?.getAttribute('value')).toBe('LSE');
    // CSV is for lists only.
    expect(el.querySelector('input[name="u-source"]')).toBeNull();
    type('#u-exchange', 'lse');
    el.querySelector<HTMLInputElement>('#u-delisted')!.click();
    fixture.detectChanges();

    button('Create universe')!.click();
    const post = await nextRequest(http, '/api/universes', 'POST');
    expect(post.request.body).toMatchObject({ id: 'tech', kind: 'exchange', csv: null });
    expect(post.request.body.spec).toMatchObject({ exchange: 'LSE', include_delisted: false });
    post.flush({ id: 'tech', kind: 'exchange', spec: {} });
    (await nextRequest(http, '/api/universes')).flush(page(UNIVERSES));
    await settle();
    expect(navigate).toHaveBeenCalledWith(['/universes', 'tech']);
  });

  it('asks for at least one ticker on a list', async () => {
    button('New universe')!.click();
    fixture.detectChanges();
    type('#u-name', 'Mine');
    // A new list starts empty; the example sits in the placeholder.
    expect(tickerChips(el, 'u-tickers')).toEqual([]);
    button('Create universe')!.click();
    fixture.detectChanges();
    expect(el.textContent).toContain('Enter at least one ticker.');
    expect(http.match((r) => r.method === 'POST')).toEqual([]);
  });

  it('holds a list while a typed ticker matches no instrument', async () => {
    button('New universe')!.click();
    fixture.detectChanges();
    type('#u-name', 'Mine');
    setTickers(fixture, 'u-tickers', ['AAPL.US']);
    setUnresolved(fixture, 'u-tickers', ['ZZZQ']);
    button('Create universe')!.click();
    fixture.detectChanges();
    expect(el.textContent).toContain('ZZZQ matches no instrument. Fix or remove it.');
    expect(http.match((r) => r.method === 'POST')).toEqual([]);
  });

  it('offers the definition as JSON, as an advanced option', async () => {
    vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    button('New universe')!.click();
    fixture.detectChanges();
    type('#u-name', 'Raw');
    setTickers(fixture, 'u-tickers', ['NVDA.US']);
    button('Edit as JSON')!.click();
    fixture.detectChanges();
    const spec = el.querySelector<HTMLTextAreaElement>('#u-spec')!;
    expect(JSON.parse(spec.value)).toMatchObject({ tickers: ['NVDA.US'] });
    expect(el.querySelector('label[for="u-spec"]')!.textContent).toContain('Definition (JSON)');
    type('#u-spec', '{"tickers": ["TSLA.US"]}');
    button('Create universe')!.click();
    const post = await nextRequest(http, '/api/universes', 'POST');
    expect(post.request.body.spec).toEqual({ tickers: ['TSLA.US'] });
    post.flush({ id: 'raw', kind: 'list', spec: {} });
    (await nextRequest(http, '/api/universes')).flush(page(UNIVERSES));
    await settle();
  });

  it('creates a list universe from an uploaded CSV and fills it at once', async () => {
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    button('New universe')!.click();
    fixture.detectChanges();
    type('#u-name', 'Watch2');
    el.querySelectorAll<HTMLInputElement>('input[name="u-source"]')[1].click();
    fixture.detectChanges();

    const file = new File(['ticker,start_date\nAAPL.US,2020-01-02\n'], 'names.csv', {
      type: 'text/csv',
    });
    const input = el.querySelector<HTMLInputElement>('#u-csv')!;
    Object.defineProperty(input, 'files', { value: [file] });
    input.dispatchEvent(new Event('change'));
    await settle();
    expect(el.textContent).toContain('Chosen: names.csv.');

    button('Create universe')!.click();
    const post = await nextRequest(http, '/api/universes', 'POST');
    expect(post.request.body).toMatchObject({
      id: 'watch2',
      kind: 'list',
      spec: {},
      csv: 'ticker,start_date\nAAPL.US,2020-01-02\n',
    });
    post.flush({ id: 'watch2', kind: 'list', spec: {} });
    (await nextRequest(http, '/api/universes')).flush(page(UNIVERSES));
    await settle();
    // A list refreshes on its page right away: no manual Refresh and confirm.
    expect(navigate).toHaveBeenCalledWith(['/universes', 'watch2'], {
      queryParams: { fill: 1 },
    });
  });

  it('imports an index history', async () => {
    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    button('Import history')!.click();
    fixture.detectChanges();
    expect(el.textContent).toContain('Enter the index id');
    expect(confirm).not.toHaveBeenCalled();

    type('#ix-id', 'sp500');
    type('#ix-content', 'date,ticker,action\n2024-01-02,AAPL.US,member');
    button('Import history')!.click();
    const post = await nextRequest(http, '/api/universes/index-history', 'POST');
    expect(post.request.body).toEqual({
      index_id: 'sp500',
      format: 'csv',
      content: 'date,ticker,action\n2024-01-02,AAPL.US,member',
    });
    post.flush({ index_id: 'sp500', as_of: '2024-01-02', constituents: 1, changes: 0 });
    await settle();
    expect(success).toHaveBeenCalledWith('Imported 1 members and 0 changes for sp500.');
  });

  it('names universes, with the id only as a detail', () => {
    const titles = [...el.querySelectorAll('[aria-labelledby="list-title"] a')].map((a) =>
      a.textContent?.trim(),
    );
    expect(titles).toContain('US large caps');
    expect(titles).toContain('watch');
    expect(el.textContent).not.toContain('the lake');
  });

  describe('as a viewer', () => {
    beforeAll(() => (me = { ...TRADER, role: 'viewer', scopes: ['read'] }));
    afterAll(() => (me = ADMIN));

    it('sees why New universe is off, and no index history', () => {
      expect(button('New universe')!.disabled).toBe(true);
      expect(el.textContent).toContain('Traders and admins only.');
      expect(button('Import history')).toBeUndefined();
      expect(el.querySelector('app-symbol-changes')).toBeNull();
      const last = [...el.querySelectorAll('.permission-note')].at(-1)!;
      expect(last.textContent?.replace(/\s+/g, ' ')).toContain(
        'Index history and symbol changes: Admins only.',
      );
    });
  });
});
