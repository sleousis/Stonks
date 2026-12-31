import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import type { ConnectionView, ProviderView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { nextRequest, tick } from '../../../testing/http';
import { BROWSER_REDIRECT } from './browser-redirect';
import { ConnectionsPage } from './connections.page';
import {
  ALPACA,
  DEGIRO_PRESETS,
  ETORO,
  KRAKEN,
  SNAPTRADE,
  connection,
  sessionStub,
} from './connections.fixtures';

describe('ConnectionsPage', () => {
  let fixture: ComponentFixture<ConnectionsPage>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.fn>;
  let go: ReturnType<typeof vi.fn>;

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  function button(text: string): HTMLButtonElement | undefined {
    return [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text);
  }

  function type(selector: string, value: string): void {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  async function setUp(
    opts: { allowed?: boolean; providers?: ProviderView[]; connections?: ConnectionView[] } = {},
  ): Promise<void> {
    confirm = vi.fn().mockResolvedValue(true);
    go = vi.fn();
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: ConfirmService, useValue: { confirm } },
        { provide: SessionService, useValue: sessionStub(opts.allowed ?? true) },
        {
          provide: BROWSER_REDIRECT,
          useValue: { origin: () => 'https://stonks.test', go },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(ConnectionsPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    const list = opts.connections ?? [];
    (await nextRequest(http, '/api/connections/providers')).flush(
      opts.providers ?? [ALPACA, SNAPTRADE],
    );
    (await nextRequest(http, '/api/connections')).flush({
      items: list,
      total: list.length,
      limit: 500,
      offset: 0,
    });
    (await nextRequest(http, '/api/statement-imports/presets')).flush(
      [...DEGIRO_PRESETS].reverse(),
    );
    await settle();
  }

  afterEach(() => http.verify());

  it('shows each provider with what it gives and how you connect', async () => {
    await setUp();
    const cards = el.querySelectorAll('.provider');
    expect(cards.length).toBe(2);
    expect(cards[0].textContent).toContain('Alpaca');
    expect(cards[0].textContent).toContain('Reads positions, cash and activity.');
    expect(cards[0].textContent).toContain('API keys');
    expect(cards[1].textContent).toContain('sign in on the SnapTrade site');
    expect(button('Connect with keys')).toBeDefined();
    expect(button('Sign in at SnapTrade')).toBeDefined();
  });

  it('says exactly when Stonks trades, per broker, in two sentences (F53)', async () => {
    await setUp();
    const cards = el.querySelectorAll('.provider');
    expect(cards[0].textContent).toContain('Reads, and places orders when you allow it.');
    expect(cards[1].textContent).toContain('Reads only. It never places an order there.');
    const when = el.querySelector('.when')!;
    expect(when.textContent).toContain('Read-only brokers never get orders.');
    expect(when.textContent).toContain('Approve each trade');
    expect(when.textContent).toContain('Automatic');
    expect(when.textContent).not.toContain(';');
    // The page sits under Going live: its back link, no second link here (F95).
    expect(when.querySelector('a')).toBeNull();
    expect(el.querySelector('app-page-header a[href="/going-live"]')).not.toBeNull();
  });

  it('puts Connect a broker right under your connections', async () => {
    await setUp();
    // The title without its count.
    const headings = [...el.querySelectorAll('h2')].map((h) => h.firstChild?.textContent?.trim());
    expect(headings.slice(0, 2)).toEqual(['Your connections', 'Connect a broker']);
  });

  it('runs IBKR through a gateway picked from a list, never a password', async () => {
    const ibkr: ProviderView = {
      ...ALPACA,
      name: 'ibkr',
      display_name: 'Interactive Brokers',
      credential_fields: ['gateway'],
      has_paper: false,
      needs_gateway: true,
      gateways: ['live', 'paper'],
    };
    await setUp({ providers: [ibkr] });
    // The panel for your own login reads its own list, empty here.
    (await nextRequest(http, '/api/connections/gateways')).flush([]);
    await settle();
    const card = el.querySelector('.provider')!;
    expect(card.textContent).toContain('Runs through an IB Gateway on the server.');
    expect(card.textContent).not.toContain('API keys');
    button('Connect')!.click();
    fixture.detectChanges();
    expect(el.querySelector('form.keys input[type="password"]')).toBeNull();
    const select = el.querySelector<HTMLSelectElement>('#key-ibkr-gateway')!;
    expect([...select.options].map((o) => o.value)).toEqual(['', 'live', 'paper']);
  });

  it('tells an admin which brokers are turned off and where to turn them on', async () => {
    await setUp({ providers: [ALPACA, { ...SNAPTRADE, enabled: false }] });
    expect(el.querySelectorAll('.provider').length).toBe(1);
    const off = el.querySelector('.turned-off')!;
    expect(off.textContent).toContain('SnapTrade is turned off. Turn it on in System settings.');
    expect(off.querySelector('a')?.getAttribute('href')).toBe('/ops/settings');
  });

  it('explains the empty state and points at the brokers right below it (F95)', async () => {
    await setUp();
    expect(el.textContent).toContain('No broker connected yet');
    expect(el.textContent).toContain('positions, cash and activity');
    // No second way to connect: the list below is the one.
    expect(button('Connect a broker')).toBeUndefined();
  });

  it('has one way to import and no extra Going live link (F95)', async () => {
    await setUp();
    const imports = [...el.querySelectorAll('a')].filter((a) =>
      a.textContent?.trim().startsWith('Import a CSV'),
    );
    expect(imports.length).toBe(1);
    expect(el.querySelector('app-page-header .btn')).toBeNull();
    expect([...el.querySelectorAll('a')].some((a) => a.textContent?.includes('checklist'))).toBe(
      false,
    );
  });

  it('names a test provider as such (F142)', async () => {
    await setUp({ providers: [{ ...ALPACA, name: 'fake', display_name: 'Fake broker' }] });
    const names = [...el.querySelectorAll('.provider h3')].map((h) => h.textContent?.trim());
    expect(names).toEqual(['Test broker (development only)']);
    expect(el.textContent).not.toContain('Fake broker');
  });

  it('says an admin must turn brokers on when none are listed', async () => {
    await setUp({ providers: [] });
    expect(el.textContent).toContain('No brokers are turned on yet');
    expect(el.textContent).toContain('An admin must turn on a broker');
  });

  it('shows no card for a provider that is turned off', async () => {
    await setUp({
      providers: [
        { ...ALPACA, enabled: false },
        { ...SNAPTRADE, enabled: false },
      ],
    });
    expect(el.textContent).toContain('No brokers are turned on yet');
    expect(el.querySelectorAll('.provider').length).toBe(0);
    expect(el.textContent).toContain('Alpaca and SnapTrade are turned off.');
    expect(button('Connect with keys')).toBeUndefined();
  });

  it('says when a provider has paper accounts', async () => {
    await setUp();
    const cards = el.querySelectorAll('.provider');
    expect(cards[0].textContent).toContain('Paper accounts work too.');
    expect(cards[1].textContent).not.toContain('Paper accounts');
  });

  it('names CSV imports plainly and links them to the import page', async () => {
    await setUp({
      connections: [connection({ provider: 'csv', label: 'CSV statements' })],
    });
    const row = el.querySelector('.connection')!;
    expect(row.getAttribute('href')).toBe('/connections/import');
    expect(row.textContent).toContain('CSV imports');
    expect(row.textContent).not.toContain('CSV statements');
    expect(row.textContent).toContain('Last import');
    expect(row.textContent).not.toContain('Last sync');
  });

  it('says paper trading needs no broker when none is connected (REQ-EXEC-CONN-14)', async () => {
    await setUp();
    const empty = el.querySelector('app-empty-state')!;
    expect(empty.textContent).toContain('every portfolio can trade on paper without a broker');
    expect(empty.querySelector('a')?.getAttribute('href')).toContain('#providers-title');
    expect(el.querySelector('#providers-title')).not.toBeNull();
    expect(el.querySelector('app-error-state')).toBeNull();
  });

  it('shows each sync state, and why a failed one failed (REQ-EXEC-CONN-12)', async () => {
    const at = '2026-09-25T14:00:00Z';
    await setUp({
      connections: [
        connection({ id: 'a' }),
        connection({ id: 'b', sync_state: 'synced', last_sync_at: at }),
        connection({ id: 'c', sync_state: 'stale', last_sync_at: at }),
        connection({
          id: 'd',
          sync_state: 'error',
          last_sync_at: at,
          last_error: 'the broker is busy',
          next_sync_at: '2026-09-25T15:00:00Z',
        }),
      ],
    });
    const rows = [...el.querySelectorAll('.connection-list li')];
    const states = rows.map((r) => r.querySelector('[data-testid="sync-state"]')?.textContent);
    expect(states[0]).toContain('Never synced');
    expect(states[1]).toContain('Synced');
    expect(states[2]).toContain('Out of date');
    expect(states[3]).toContain('Sync failed');
    expect(rows[1].querySelector('.note')).toBeNull();
    expect(rows[2].querySelector('.note')?.textContent).toContain('overdue');
    const failed = rows[3].querySelector('.note')!;
    expect(failed.textContent).toContain('the broker is busy');
    expect(failed.textContent).toContain('tries again at');
    expect(failed.querySelector('button')?.textContent?.trim()).toBe('Try again now');
  });

  it('lists connections with status, last sync and account count', async () => {
    await setUp({
      connections: [
        connection({ last_sync_at: new Date().toISOString(), label: 'Main', accounts_count: 2 }),
      ],
    });
    const row = el.querySelector('.connection')!;
    expect(row.getAttribute('href')).toBe('/connections/con_1');
    expect(row.textContent).toContain('Alpaca');
    expect(row.textContent).toContain('Main');
    expect(row.textContent).toContain('Connected');
    expect(row.querySelector('.num')?.textContent?.trim()).toBe('2');
    expect(el.textContent).not.toContain('No broker connected yet');
  });

  it('posts the typed keys as password fields, with the paper flag, then opens the connection', async () => {
    await setUp();
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    button('Connect with keys')!.click();
    fixture.detectChanges();

    const inputs = el.querySelectorAll<HTMLInputElement>('form.keys input[type="password"]');
    expect(inputs.length).toBe(2);
    expect(el.querySelector('label[for="key-alpaca-api_key"]')?.textContent).toContain('API key');

    // Nothing is sent until every key is filled in.
    button('Connect')!.click();
    await settle();
    expect(confirm).not.toHaveBeenCalled();
    expect(el.textContent).toContain('Enter the secret key.');
    expect(el.textContent).toContain('Enter the API key.');

    type('#key-alpaca-api_key', ' AK1 ');
    type('#key-alpaca-secret_key', 'SK1');
    button('Connect')!.click();
    await settle();
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ title: 'Connect Alpaca?' }));

    const req = await nextRequest(http, '/api/connections/keys', 'POST');
    expect(req.request.body).toEqual({
      provider: 'alpaca',
      fields: { api_key: 'AK1', secret_key: 'SK1', paper: 'true' },
      label: null,
    });
    req.flush(connection({ id: 'con_9' }));
    await settle();
    expect(success).toHaveBeenCalledWith('Connected Alpaca.');
    expect(navigate).toHaveBeenCalledWith(['/connections', 'con_9']);
    // The form closed and the keys are gone from the page.
    expect(el.querySelector('form.keys')).toBeNull();
  });

  it('names the company behind a crypto exchange and links to its key page', async () => {
    await setUp({ providers: [KRAKEN] });
    const card = el.querySelector('.provider')!;
    expect(card.textContent).toContain(
      'You deal with Payward Europe Solutions Limited, licensed in Ireland by Central Bank of Ireland (CBI).',
    );
    button('Connect with keys')!.click();
    fixture.detectChanges();
    const form = el.querySelector('form.keys')!;
    expect(form.textContent).toContain('Stonks refuses a key that can move money out.');
    expect(form.querySelector('a')!.getAttribute('href')).toBe(
      'https://www.kraken.com/u/security/api',
    );
    expect(form.textContent).toContain('Private key');
  });

  it('connects eToro with its API key and user key, as a real account when unticked', async () => {
    await setUp({ providers: [ETORO] });
    const card = el.querySelector('.provider')!;
    expect(card.textContent).toContain('Reads, and places orders when you allow it.');
    expect(card.textContent).toContain('You paste API keys from your eToro account.');
    button('Connect with keys')!.click();
    fixture.detectChanges();
    // The keys are typed in a side sheet.
    expect(el.textContent).toContain('In eToro open Settings, then Trading, then API keys.');
    expect(el.textContent).toContain('Untick only for real-money keys.');
    expect(el.querySelector('label[for="key-etoro-api_key"]')?.textContent).toContain('API key');
    expect(el.querySelector('label[for="key-etoro-user_key"]')?.textContent).toContain('User key');
    expect(el.textContent).toContain('paper or demo account keys');
    type('#key-etoro-api_key', 'PUB1');
    type('#key-etoro-user_key', 'USR1');
    const demo = el.querySelector<HTMLInputElement>('form.keys input[type="checkbox"]')!;
    demo.click();
    fixture.detectChanges();
    button('Connect')!.click();
    await settle();
    const req = await nextRequest(http, '/api/connections/keys', 'POST');
    expect(req.request.body).toEqual({
      provider: 'etoro',
      fields: { api_key: 'PUB1', user_key: 'USR1', paper: 'false' },
      label: null,
    });
    req.flush(connection({ id: 'con_e', provider: 'etoro' }));
    await settle();
  });

  it('starts the hosted sign-in and sends the browser to its URL', async () => {
    await setUp();
    button('Sign in at SnapTrade')!.click();
    await settle();
    expect(confirm).toHaveBeenCalled();
    const req = await nextRequest(http, '/api/connections/portal', 'POST');
    expect(req.request.body).toEqual({
      provider: 'snaptrade',
      redirect_uri: 'https://stonks.test/connections/callback',
    });
    req.flush({
      connection_id: 'con_2',
      url: 'https://app.snaptrade.test/login?x=1',
      expires_at: '2026-09-26T10:00:00Z',
    });
    await settle();
    expect(go).toHaveBeenCalledWith('https://app.snaptrade.test/login?x=1');
  });

  it('does nothing when the trader cancels the hosted sign-in', async () => {
    await setUp();
    confirm.mockResolvedValue(false);
    button('Sign in at SnapTrade')!.click();
    await settle();
    expect(http.match('/api/connections/portal')).toEqual([]);
    expect(go).not.toHaveBeenCalled();
  });

  it('shows a viewer no connect buttons and says why', async () => {
    await setUp({ allowed: false });
    expect(button('Connect with keys')).toBeUndefined();
    expect(button('Sign in at SnapTrade')).toBeUndefined();
    expect(button('Connect a broker')).toBeUndefined();
    expect(el.textContent).toContain('Traders only.');
  });

  it('shows DEGIRO as a broker read from its exports, never a connection', async () => {
    await setUp();
    const panel = el.querySelector('app-broker-exports-panel') as HTMLElement;
    expect(panel.textContent).toContain('Brokers without a connection');
    expect(panel.textContent).toContain('DEGIRO');
    expect(panel.textContent).toContain('Reads only, from 3 files you export');
    // The export steps show on the import page, once DEGIRO is picked (F95).
    expect(panel.querySelector('ol.exports')).toBeNull();
    const go = panel.querySelector<HTMLAnchorElement>('a.btn')!;
    expect(go.textContent?.trim()).toBe('Import DEGIRO files');
    expect(go.getAttribute('href')).toBe('/connections/import?preset=degiro_transactions');
    // DEGIRO is not offered as a provider to sign in to
    expect([...el.querySelectorAll('.provider h3')].map((h) => h.textContent)).not.toContain(
      'DEGIRO',
    );
  });
});
