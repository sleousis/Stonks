import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { PriceAlertEventView, PriceAlertView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ToastService } from '../../core/notify/toast.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { PriceAlertsPage } from './price-alerts.page';
import { auditTable } from '../../shared/ui/data-table/table-audit';

function alert(over: Partial<PriceAlertView> = {}): PriceAlertView {
  return {
    id: 'pa_1',
    name: null,
    target_kind: 'ticker',
    ticker: 'AAA.US',
    watchlist_id: null,
    condition: 'crosses_above',
    level: 250,
    currency: 'USD',
    pct: null,
    window_days: null,
    enabled: true,
    created_at: '2026-09-20T10:00:00Z',
    updated_at: '2026-09-20T10:00:00Z',
    ...over,
  };
}

function firing(over: Partial<PriceAlertEventView> = {}): PriceAlertEventView {
  return {
    id: 1,
    rule_id: 'pa_2',
    ticker: 'BBB.US',
    price: 51.5,
    currency: 'USD',
    detail: 'BBB.US moved 9% in 5 days',
    observed_at: '2026-09-25',
    created_at: '2026-09-25T22:00:00Z',
    ...over,
  };
}

const RULES = [
  alert(),
  alert({
    id: 'pa_2',
    name: 'Tech swings',
    target_kind: 'watchlist',
    ticker: null,
    watchlist_id: 'wl_1',
    condition: 'moves_pct',
    level: null,
    currency: null,
    pct: 8,
    window_days: 5,
    enabled: false,
  }),
];

describe('PriceAlertsPage', () => {
  let fixture: ComponentFixture<PriceAlertsPage>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockReturnValue(true);
    vi.spyOn(session, 'whyNot').mockReturnValue(null);
  });

  afterEach(() => http.verify());

  async function settle() {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  async function render(rules = RULES, events = [firing()], made: object[] = []) {
    fixture = TestBed.createComponent(PriceAlertsPage);
    fixture.detectChanges();
    (await nextRequest(http, '/api/assistant/created-objects')).flush(made);
    (await nextRequest(http, '/api/price-alerts')).flush(page(rules));
    (await nextRequest(http, '/api/watchlists')).flush(
      page([
        {
          id: 'wl_1',
          name: 'Tech',
          tickers: ['BBB.US'],
          created_at: '2026-09-01T00:00:00Z',
          updated_at: '2026-09-01T00:00:00Z',
        },
      ]),
    );
    (await nextRequest(http, '/api/price-alerts/events')).flush({
      items: events,
      total: events.length,
      limit: 25,
      offset: 0,
    });
    await settle();
    return fixture.nativeElement as HTMLElement;
  }

  /** The alert rows (not the detail bands under them). */
  const rows = (el: HTMLElement) =>
    [
      ...el.querySelectorAll<HTMLElement>(
        'section[aria-labelledby="alerts-title"] app-data-table tbody tr',
      ),
    ].filter((tr) => tr.querySelector('.alert-cell'));
  const button = (row: HTMLElement, text: string) =>
    [...row.querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent?.trim().startsWith(text),
    )!;
  /** Opens a row's detail and returns the table, where its actions now are. */
  function details(el: HTMLElement, row: HTMLElement): HTMLElement {
    row.querySelector<HTMLButtonElement>('button[aria-label^="Details for"]')!.click();
    fixture.detectChanges();
    return el.querySelector<HTMLElement>('section[aria-labelledby="alerts-title"] app-data-table')!;
  }

  it('lists each alert in plain words with the firings below', async () => {
    const el = await render();
    expect(el.querySelector('app-notifications-tabs')).not.toBeNull();
    const [first, second] = rows(el);
    expect(first.textContent).toContain('AAA.US');
    expect(first.textContent).toMatch(/Rises above (US)?\$250\.00/);
    expect(second.textContent).toContain('Tech swings');
    expect(second.textContent).toContain('Every ticker in Tech');
    expect(second.textContent).toContain('Moves 8% either way in 5 days');
    expect(second.querySelector('.alert-cell')!.classList).toContain('off');
    const events = el.querySelector('app-price-alert-events')!;
    expect(events.textContent).toContain('BBB.US moved 9% in 5 days');
    expect(events.textContent).toContain('Tech swings');
  });

  it('shows the level, the last price, the distance to go and when it last fired', async () => {
    const el = await render([
      alert({
        last_seen: { 'AAA.US': { price: 200, observed_at: '2026-12-04' } },
        last_fired_at: '2026-12-04T22:00:00Z',
        times_fired: 2,
      }),
      RULES[1],
    ]);
    const heads = [
      ...el.querySelectorAll('section[aria-labelledby="alerts-title"] app-data-table thead th'),
    ].map((th) => th.textContent?.replace(/\s+/g, ' ').trim());
    expect(heads.slice(0, 6)).toEqual([
      'Alert',
      'Level',
      'Last price',
      expect.stringMatching(/^Distance\s*to the level$/),
      'Last fired',
      'On',
    ]);
    const [first, second] = rows(el);
    expect(first.textContent).toContain('250');
    expect(first.textContent).toContain('200.00');
    expect(first.textContent).toContain('+25.00%');
    expect(first.querySelector('time')?.getAttribute('datetime')).toBe('2026-12-04T22:00:00.000Z');
    expect(second.textContent).toContain('8% in 5 days');
    expect(second.textContent).toContain('Never');
    // The switch is named for its alert, so a screen reader hears which one.
    const toggle = second.querySelector<HTMLInputElement>('input[role="switch"]')!;
    expect(toggle.closest('label')?.textContent).toContain('Tech swings on');
    expect(toggle.checked).toBe(false);
  });

  it('states on each alert that it reads daily closes, and when', async () => {
    const el = await render([alert({ check_minutes_after_close: 40 })]);
    expect(details(el, rows(el)[0]).textContent).toContain(
      'On daily closes, 40 min after the session close',
    );
  });

  it('keeps Change and Delete in the row detail, not in every row', async () => {
    const el = await render();
    expect(button(rows(el)[0], 'Delete')).toBeUndefined();
    const table = details(el, rows(el)[0]);
    expect(button(table, 'Change')).toBeDefined();
    expect(table.textContent).toContain('Fires when');
  });

  it('says which alerts a chat created, with a link back to it (CHAT-TOOL-10)', async () => {
    const made = {
      kind: 'price_alert',
      objectId: 'pa_1',
      conversationId: 'cnv_1',
      conversationTitle: 'Apple levels',
      toolCallId: 'w1',
      createdAt: '2026-12-19T10:00:00Z',
    };
    const el = await render(RULES, [firing()], [made]);
    const first = details(el, rows(el)[0]);
    const origin = first.querySelector('app-assistant-origin')!;
    expect(origin.textContent).toContain('Created by assistant');
    expect(origin.querySelector('a')!.getAttribute('href')).toBe('/assistant/cnv_1');
    details(el, rows(el)[0]);
    const second = details(el, rows(el)[1]);
    expect(second.querySelector('app-assistant-origin')!.textContent!.trim()).toBe('');
  });

  it('meets the table bar', async () => {
    const el = await render([...RULES, alert({ id: 'pa_3', ticker: 'CCC.US', level: 40 })]);
    expect(auditTable(el, { table: 'Your price alerts' })).toEqual([]);
  });

  it('says how alerts start when there are none', async () => {
    const el = await render([], []);
    expect(el.textContent).toContain('No price alerts yet');
    expect(el.textContent).toContain('No firings yet');
  });

  it('switches an alert on', async () => {
    const el = await render();
    rows(el)[1].querySelector<HTMLInputElement>('input[type="checkbox"]')!.click();
    const req = await nextRequest(http, '/api/price-alerts/pa_2', 'PATCH');
    expect(req.request.body).toEqual({ enabled: true });
    req.flush({ ...RULES[1], enabled: true });
    (await nextRequest(http, '/api/price-alerts')).flush(page(RULES));
    await settle();
  });

  it('deletes an alert at once and puts it back on Undo (REQ-UX-SAFE-9)', async () => {
    const el = await render();
    button(details(el, rows(el)[0]), 'Delete').click();
    const req = await nextRequest(http, '/api/price-alerts/pa_1', 'DELETE');
    req.flush(null, { status: 204, statusText: 'No Content' });
    (await nextRequest(http, '/api/price-alerts')).flush(page([RULES[1]]));
    (await nextRequest(http, '/api/price-alerts/events')).flush({
      items: [],
      total: 0,
      limit: 25,
      offset: 0,
    });
    await settle();
    expect(rows(el)).toHaveLength(1);

    const said = TestBed.inject(ToastService).toasts().at(-1)!;
    expect(said.message).toBe('Deleted the alert AAA.US.');
    expect(said.action?.label).toBe('Undo');
    void said.action!.run!();
    (await nextRequest(http, '/api/price-alerts/pa_1/restore', 'POST')).flush(RULES[0]);
    (await nextRequest(http, '/api/price-alerts')).flush(page(RULES));
    (await nextRequest(http, '/api/price-alerts/events')).flush({
      items: [],
      total: 0,
      limit: 25,
      offset: 0,
    });
    await settle();
    expect(rows(el)).toHaveLength(2);
  });

  it('opens an alert in the editor and saves the change', async () => {
    const el = await render();
    button(details(el, rows(el)[0]), 'Change').click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/price-alerts/quote')).flush({
      ticker: 'AAA.US',
      has_prices: true,
      last_close: 240,
      last_close_on: '2026-09-25',
      currency: 'USD',
    });
    expect(el.querySelector('#alert-editor-title')?.textContent).toContain('Change the alert');
    const level = el.querySelector<HTMLInputElement>('#pa-level')!;
    level.value = '260';
    level.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    el.querySelector<HTMLButtonElement>('app-price-alert-editor button[type="submit"]')!.click();
    (await nextRequest(http, '/api/price-alerts/pa_1', 'PATCH')).flush(alert({ level: 260 }));
    (await nextRequest(http, '/api/price-alerts')).flush(page([alert({ level: 260 })]));
    await settle();
    expect(el.querySelector('#alert-editor-title')?.textContent).toContain('New price alert');
  });

  it('flags an alert that has had no prices for a while', async () => {
    const el = await render([
      alert({ missing_prices: true, no_price_runs: 5, no_price_tickers: ['AAA.US'] }),
    ]);
    const [row] = rows(el);
    expect(row.querySelector('.rule.warn')?.textContent).toContain(
      'No prices for AAA.US in the last 5 checks',
    );
  });

  it('filters the firings to one alert', async () => {
    const el = await render();
    const select = el.querySelector<HTMLSelectElement>('#pa-events-rule')!;
    select.value = 'pa_2';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const req = await nextRequest(http, '/api/price-alerts/events');
    expect(req.request.urlWithParams).toContain('rule_id=pa_2');
    req.flush({ items: [firing()], total: 1, limit: 25, offset: 0 });
    await settle();
  });
});
