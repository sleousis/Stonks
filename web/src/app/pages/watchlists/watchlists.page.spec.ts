import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { WatchlistView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { WatchlistContextService } from '../../core/watchlists/watchlist-context.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { latest, showLatestPrices } from '../../../testing/live-prices';
import { nextRequest, page, tick } from '../../../testing/http';
import { setTickers, setUnresolved, tickerChips } from '../../../testing/ticker-field';
import { auditTable } from '../../shared/ui/data-table/table-audit';
import { WatchlistsPage, labLink, quoteFrom } from './watchlists.page';

const TECH: WatchlistView = {
  id: 'wl_1',
  name: 'Tech',
  tickers: ['AAPL.US', 'MSFT.US'],
  created_at: '2026-09-27T00:00:00Z',
  updated_at: '2026-09-27T00:00:00Z',
};

describe('WatchlistsPage', () => {
  let http: HttpTestingController;
  const confirm = vi.fn();

  beforeEach(async () => {
    confirm.mockReset();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ConfirmService, useValue: { confirm } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush(TRADER);
    await loading;
  });

  afterEach(() => {
    flushBars();
    flushOrigins();
    http.verify();
  });

  /** Answer every pending read of what a chat created (CHAT-TOOL-10). */
  function flushOrigins(made: object[] = []): void {
    http
      .match((r) => r.url.startsWith('/api/assistant/created-objects'))
      .forEach((r) => r.flush(made));
  }

  /** Answer every pending bars read: closes 100 then 102 (+2%). */
  function flushBars(since: string | null = null): void {
    for (const r of http.match((x) => x.url.split('?')[0] === '/api/market/bars')) {
      const ticker =
        r.request.params.get('ticker') ??
        new URL(r.request.urlWithParams, 'http://x').searchParams.get('ticker');
      r.flush({
        ticker,
        currency: 'USD',
        interval: '1d',
        truncated: false,
        day_change_since: since,
        bars: [
          {
            timestamp: '2026-10-08',
            open: 99,
            high: 101,
            low: 98,
            close: 100,
            adj_close: 100,
            volume: 1,
          },
          {
            timestamp: '2026-10-09',
            open: 100,
            high: 103,
            low: 99,
            close: 102,
            adj_close: 102,
            volume: 1,
          },
        ],
      });
    }
  }

  async function render(lists: WatchlistView[]) {
    const fixture = TestBed.createComponent(WatchlistsPage);
    fixture.detectChanges();
    (await nextRequest(http, '/api/watchlists')).flush(page(lists));
    await tick();
    fixture.detectChanges();
    return fixture;
  }

  /** The prices are in, so the page shows (its first view waits for them). */
  async function drawn(fixture: ComponentFixture<WatchlistsPage>): Promise<void> {
    for (let i = 0; i < 4; i++) {
      flushBars();
      await tick(3);
      fixture.detectChanges();
    }
  }

  function button(el: HTMLElement, text: string): HTMLButtonElement {
    const b = [...el.querySelectorAll('button')].find((x) => x.textContent?.trim() === text);
    if (!b) throw new Error(`no "${text}" button`);
    return b;
  }

  it('says a chat created the list, with a link back to it (CHAT-TOOL-10)', async () => {
    const made = {
      kind: 'watchlist',
      objectId: 'wl_1',
      conversationId: 'cnv_5',
      conversationTitle: 'Chip makers',
      toolCallId: 'c1',
      createdAt: '2026-12-19T10:00:00Z',
    };
    const fixture = await render([TECH]);
    // It reads again once the lists arrive, so answer each read.
    for (let i = 0; i < 3; i++) {
      flushOrigins([made]);
      await tick();
      fixture.detectChanges();
    }
    const origin = (fixture.nativeElement as HTMLElement).querySelector('app-assistant-origin')!;
    expect(origin.textContent).toContain('Created by assistant');
    expect(origin.querySelector('a')!.getAttribute('href')).toBe('/assistant/cnv_5');
  });

  it('links each ticker to its chart and the list to the lab', async () => {
    const fixture = await render([TECH]);
    const el: HTMLElement = fixture.nativeElement;
    await drawn(fixture);
    const links = [...el.querySelectorAll('.ticker-link')].map((a) => a.getAttribute('href'));
    expect(links).toEqual(['/charts/AAPL.US', '/charts/MSFT.US']);
    const lab = [...el.querySelectorAll('a')].find((a) =>
      a.textContent?.includes('Open in the lab'),
    );
    expect(lab?.getAttribute('href')).toBe('/lab?tickers=AAPL.US,MSFT.US');
    expect(labLink(TECH)).toEqual({ tickers: 'AAPL.US,MSFT.US' });
    const alike = [...el.querySelectorAll('a')].find((a) =>
      a.textContent?.includes('What moves together'),
    );
    expect(alike?.getAttribute('href')).toBe(`/insights/together?of=watchlist&list=${TECH.id}`);
    // F37: price alerts are reached from the lists, and no callout repeats the empty state (F128).
    const alerts = [...el.querySelectorAll('a')].find(
      (a) => a.textContent?.trim() === 'Set price alerts',
    );
    expect(alerts?.getAttribute('href')).toBe('/notifications/price-alerts');
    expect(el.querySelector('aside .callout')).toBeNull();
  });

  it('shows each ticker with its last close, day change and a sparkline', async () => {
    const fixture = await render([TECH]);
    const el: HTMLElement = fixture.nativeElement;
    await tick(5);
    flushBars();
    await tick(5);
    fixture.detectChanges();
    const row = el.querySelector('tbody tr')!;
    expect(row.textContent).toContain('102');
    expect(row.textContent).toContain('+2.00%');
    expect(row.querySelector('app-sparkline svg')).not.toBeNull();
    expect(el.querySelector('[role="tab"]')?.textContent).toContain('Tech');
    expect(el.textContent).toContain('2 of 2 rose');
    // A captioned table with money in its currency and a sortable day change.
    expect(el.querySelector('caption')?.textContent).toContain('Tickers in Tech');
    expect(row.textContent).toContain('$102.00');
    const day = [...el.querySelectorAll('thead th')].find((th) => th.textContent?.includes('Day'))!;
    expect(day.querySelector('button.sort')).not.toBeNull();
    expect(auditTable(el)).toEqual([]);
  });

  it('leads with a price newer than the last close (REQ-LEAD-LIVE-5)', async () => {
    showLatestPrices(latest());
    const fixture = await render([TECH]);
    const el: HTMLElement = fixture.nativeElement;
    await tick(5);
    flushBars();
    await tick(5);
    fixture.detectChanges();
    const [apple, microsoft] = [...el.querySelectorAll('tbody tr')].map((r) => r.textContent);
    expect(apple).toContain('$105.00');
    expect(apple).toContain('+5.00%');
    expect(apple).toContain('Real time, Cboe only, 3 s ago');
    expect(microsoft).toContain('$102.00');
    expect(microsoft).toContain('+2.00%');
  });

  it('reads a quote from daily bars', () => {
    expect(quoteFrom('A', [{ close: 10 }, { close: 11, adj_close: 11 }])).toEqual({
      ticker: 'A',
      last: 11,
      change: expect.closeTo(0.1, 6),
      closes: [10, 11],
      currency: null,
      since: null,
    });
    expect(quoteFrom('A', [], 'EUR')).toEqual({
      ticker: 'A',
      last: null,
      change: null,
      closes: [],
      currency: 'EUR',
      since: null,
    });
  });

  it('creates a list from the ticker field', async () => {
    const fixture = await render([]);
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('h1')?.textContent).toContain('Watchlists');
    expect(el.textContent).toContain('No lists yet');
    const name = el.querySelector<HTMLInputElement>('#wl-name')!;
    name.value = 'Tech';
    name.dispatchEvent(new Event('input'));
    setTickers(fixture, 'wl-tickers', ['AAPL.US', 'MSFT.US']);
    button(el, 'Save list').click();
    const req = await nextRequest(http, '/api/watchlists', 'POST');
    expect(req.request.body).toEqual({ name: 'Tech', tickers: ['AAPL.US', 'MSFT.US'] });
    req.flush(TECH);
    // The page and the shared filter both read the lists again.
    const reads = http.match((r) => r.url.split('?')[0] === '/api/watchlists');
    for (const r of reads) r.flush(page([TECH]));
    await tick(5);
    for (const r of http.match((x) => x.url.split('?')[0] === '/api/watchlists')) {
      r.flush(page([TECH]));
    }
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Tech');
  });

  it('holds a new list while a typed code matches no instrument', async () => {
    const fixture = await render([]);
    const el: HTMLElement = fixture.nativeElement;
    const name = el.querySelector<HTMLInputElement>('#wl-name')!;
    name.value = 'Tech';
    name.dispatchEvent(new Event('input'));
    setTickers(fixture, 'wl-tickers', ['AAPL.US']);
    setUnresolved(fixture, 'wl-tickers', ['ZZZQ', 'QQQZ']);
    button(el, 'Save list').click();
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('[role=alert]')?.textContent).toContain(
      'No instrument matches ZZZQ, QQQZ. Fix the spelling or remove them.',
    );
    http.expectNone((r) => r.method === 'POST');
  });

  it('links what is missing to its field, and Cancel gives the focus back to Edit (WCAG 3.3.1, 2.4.3)', async () => {
    const fixture = await render([TECH]);
    const el: HTMLElement = fixture.nativeElement;
    document.body.append(el);
    await drawn(fixture);
    button(el, 'Save list').click();
    await tick(3);
    fixture.detectChanges();
    await tick(3);
    const name = el.querySelector<HTMLInputElement>('#wl-name')!;
    expect(name.getAttribute('aria-describedby')).toBe('wl-new-error');
    expect(el.querySelector('#wl-new-error')?.textContent).toContain('Give the list a name.');
    button(el, 'Edit').focus();
    button(el, 'Edit').click();
    await tick(3);
    fixture.detectChanges();
    // The Edit button makes way for the form: its first field takes the focus.
    expect(document.activeElement?.id).toBe(`wl-edit-name-${TECH.id}`);
    // The ticker field's own sheet has a Cancel too.
    const cancel = el.querySelector<HTMLButtonElement>('.edit > .actions .btn-ghost')!;
    cancel.focus();
    cancel.click();
    fixture.detectChanges();
    await tick(3);
    fixture.detectChanges();
    expect(document.activeElement).toBe(button(el, 'Edit'));
    el.remove();
  });

  it('shows the page in one go, once the lists and their prices are in (REQ-UX-PAGE-8)', async () => {
    const fixture = await render([TECH]);
    const el: HTMLElement = fixture.nativeElement;
    const content = el.querySelector('app-first-view .content') as HTMLElement;
    expect(content.hidden).toBe(true);
    await drawn(fixture);
    expect(content.hidden).toBe(false);
    expect(el.querySelector('app-first-view app-loading-state.hold')).toBeNull();
  });

  it('edits a list with the ticker field, keeping the API shape', async () => {
    const fixture = await render([TECH]);
    const el: HTMLElement = fixture.nativeElement;
    button(el, 'Edit').click();
    fixture.detectChanges();
    expect(tickerChips(el, 'wl-edit-tickers-wl_1')).toEqual(['AAPL.US', 'MSFT.US']);
    setTickers(fixture, 'wl-edit-tickers-wl_1', ['AAPL.US', 'MSFT.US', 'NVDA.US']);
    button(el, 'Save changes').click();
    const req = await nextRequest(http, '/api/watchlists/wl_1', 'PATCH');
    expect(req.request.body).toEqual({
      name: 'Tech',
      tickers: ['AAPL.US', 'MSFT.US', 'NVDA.US'],
    });
    req.flush({ ...TECH, tickers: ['AAPL.US', 'MSFT.US', 'NVDA.US'] });
    await tick(5);
    for (const r of http.match((x) => x.url.split('?')[0] === '/api/watchlists')) {
      r.flush(page([TECH]));
    }
    await tick(5);
    for (const r of http.match((x) => x.url.split('?')[0] === '/api/watchlists')) {
      r.flush(page([TECH]));
    }
  });

  it('asks before deleting, and drops the list as a filter', async () => {
    const ctx = TestBed.inject(WatchlistContextService);
    ctx.select('wl_1');
    confirm.mockResolvedValue(true);
    const fixture = await render([TECH]);
    const el: HTMLElement = fixture.nativeElement;
    button(el, 'Delete').click();
    await tick();
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Delete Tech?', tone: 'danger' }),
    );
    (await nextRequest(http, '/api/watchlists/wl_1', 'DELETE')).flush(null, {
      status: 204,
      statusText: 'No Content',
    });
    await tick(5);
    for (const r of http.match((x) => x.url.split('?')[0] === '/api/watchlists')) {
      r.flush(page([]));
    }
    await tick(5);
    for (const r of http.match((x) => x.url.split('?')[0] === '/api/watchlists')) {
      r.flush(page([]));
    }
    expect(ctx.selectedId()).toBeNull();

    // Undo puts the list back (REQ-UX-SAFE-9).
    const said = TestBed.inject(ToastService).toasts().at(-1)!;
    expect(said.action?.label).toBe('Undo');
    void said.action!.run!();
    (await nextRequest(http, '/api/watchlists/wl_1/restore', 'POST')).flush(TECH);
    for (let i = 0; i < 2; i++) {
      await tick(5);
      for (const r of http.match((x) => x.url.split('?')[0] === '/api/watchlists')) {
        r.flush(page([TECH]));
      }
    }
    await tick(5);
    fixture.detectChanges();
    expect(el.textContent).toContain('Tech');
    for (const r of http.match(() => true)) r.flush({ bars: [] });
  });

  it('says since when a day change runs while the exchange is open (REQ-UX-DATA-4)', () => {
    const quote = quoteFrom(
      'AAPL.US',
      [{ close: 100 }, { close: 102 }],
      'USD',
      '2026-12-28T21:00Z',
    );
    expect(quote.since).toBe('2026-12-28T21:00Z');
    expect(quoteFrom('AAPL.US', [{ close: 100 }]).since).toBeNull();
  });

  it('keeps the list when the delete is cancelled', async () => {
    confirm.mockResolvedValue(false);
    const fixture = await render([TECH]);
    button(fixture.nativeElement, 'Delete').click();
    await tick();
    http.expectNone((r) => r.method === 'DELETE');
  });
});
