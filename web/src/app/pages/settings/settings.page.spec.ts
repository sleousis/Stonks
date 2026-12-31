import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, provideRouter } from '@angular/router';
import { of } from 'rxjs';

import type {
  BrokerInfo,
  CostModelPreset,
  DataSourceInfo,
  MeView,
  PublishingView,
} from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { FeatureFlagsService } from '../../core/features/feature-flags.service';
import { activeLanguage } from '../../core/i18n/language';
import { ADMIN, TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { SettingsPage } from './settings.page';
import { provideFakeCalendars } from '../../../testing/fake-calendars';

const BROKER: BrokerInfo = {
  kind: 'simulated',
  paper: true,
  allow_live: false,
  credentials_configured: false,
  real_money_books: 0,
  trades_real_money: false,
};
const SOURCES: DataSourceInfo[] = [
  { id: 'eodhd', configured: true, default: true, detail: null, licence: 'personal' },
  {
    id: 'yahoo',
    configured: false,
    default: false,
    detail: 'install the yahoo extra',
    licence: 'commercial',
  },
];
const COSTS: CostModelPreset[] = [
  {
    name: 'realistic',
    description:
      "Fees and spreads like a retail broker's, by asset class. An order of shares or bonds pays " +
      "at least 1 in the share's currency, never more than 1% of the order. Large orders also " +
      'move the price.',
    settings: {
      default: { fee_bps: 1, half_spread_bps: 2, fee_flat: 0, fee_min: 1 },
      asset_classes: { crypto: { fee_bps: 10, half_spread_bps: 5, fee_flat: 0 } },
      impact_bps: 5,
      max_impact_bps: 100,
    },
  },
];

/** Whether this install may publish records: off, as it ships. */
const PUBLISHING: PublishingView = {
  open: false,
  switch_on: false,
  blockers: [{ code: 'legal_check', text: 'x' }],
  legal_check: null,
  data_agreement: null,
  index_allowed: false,
  base_url: '',
};

describe('SettingsPage', () => {
  let fixture: ComponentFixture<SettingsPage>;
  let http: HttpTestingController;
  let el: HTMLElement;
  const assistantOff = signal(false);

  /** Sign in as `me`, render the page and answer its reads. */
  async function setup(me: MeView = ADMIN, broker: BrokerInfo = BROKER): Promise<void> {
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush(me);
    await loading;
    fixture = TestBed.createComponent(SettingsPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    if (me.role === 'admin') {
      (await nextRequest(http, '/api/brokers')).flush(broker);
      (await nextRequest(http, '/api/sources')).flush(SOURCES);
      (await nextRequest(http, '/api/lab/cost-models')).flush(COSTS);
      // The System settings form asks only once its tab is open.
      http.expectNone('/api/settings/system');
    }
    await tick();
    fixture.detectChanges();
  }

  /** Open a section by its tab, and answer the reads of the panels it shows. */
  async function open(label: string): Promise<void> {
    const tab = [...el.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find(
      (t) => t.textContent?.trim() === label,
    );
    if (!tab) throw new Error(`no "${label}" tab`);
    tab.click();
    fixture.detectChanges();
    if (label === 'System') {
      (await nextRequest(http, '/api/settings/system')).flush({ items: [] });
      (await nextRequest(http, '/api/records/publishing')).flush(PUBLISHING);
    }
    await tick();
    fixture.detectChanges();
  }

  function tabs(): string[] {
    return [...el.querySelectorAll('[role="tab"]')].map((t) => t.textContent?.trim() ?? '');
  }

  beforeEach(() => {
    sessionStorage.clear();
    assistantOff.set(false);
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideFakeCalendars(),
        {
          provide: FeatureFlagsService,
          useValue: { on: () => !assistantOff(), assistantOff: assistantOff.asReadonly() },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    activeLanguage.set('en');
    vi.restoreAllMocks();
    sessionStorage.clear();
  });

  function headings(): string[] {
    return [...el.querySelectorAll('h2, h3')].map((h) => h.textContent?.trim() ?? '');
  }

  it('splits Settings into sections, one on screen at a time (M14)', async () => {
    await setup(TRADER);
    // Sign-in lives on Profile and alert settings on Notifications: no signpost tabs.
    // Your own risk limits live on Going live now (F3).
    expect(tabs()).toEqual(['Display']);
    expect(el.querySelector('[role="tab"][aria-selected="true"]')?.textContent?.trim()).toBe(
      'Display',
    );
    const panel = el.querySelector('[role="tabpanel"]')!;
    expect(panel.getAttribute('aria-labelledby')).toBe('settings-tab-display');
    const h = headings();
    expect(h).toContain('Theme');
    expect(h).toContain('Keyboard');
    expect(h).not.toContain('API token');
    expect(el.querySelector('#api-token')).toBeNull();
    expect(el.querySelector('details.scripts')).toBeNull();
    expect(el.textContent).not.toContain('Reload system settings');
    // No system reads for a trader.
    http.expectNone('/api/brokers');
    http.expectNone('/api/risk/policy');
    http.expectNone('/api/risk/limits');
    http.verify();
  });

  it('nests panel headings under a section heading (UX-72)', async () => {
    await setup(ADMIN);
    await open('System');
    const h2 = [...el.querySelectorAll('h2')].map((h) => h.textContent?.trim());
    expect(h2).toEqual(['System']);
    expect(el.querySelector('#broker-title')?.tagName).toBe('H3');
  });

  it("shows the broker's paper or live mode as the stamp (UX-72)", async () => {
    await setup(ADMIN, { ...BROKER, paper: false });
    await open('System');
    const panel = el.querySelector('#broker-title')!.closest('section')!;
    expect(panel.querySelector('app-mode-stamp')).not.toBeNull();
    expect(panel.querySelector('app-status-pill[status="live"]')).toBeNull();
  });

  it('shows System settings on its own at /ops/settings (F24)', async () => {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideFakeCalendars(),
        { provide: FeatureFlagsService, useValue: { on: () => true, assistantOff: signal(false) } },
        {
          provide: ActivatedRoute,
          useValue: {
            snapshot: { data: { section: 'system' } },
            queryParamMap: of(convertToParamMap({})),
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush(ADMIN);
    await loading;
    fixture = TestBed.createComponent(SettingsPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, '/api/brokers')).flush(BROKER);
    (await nextRequest(http, '/api/sources')).flush(SOURCES);
    (await nextRequest(http, '/api/lab/cost-models')).flush(COSTS);
    (await nextRequest(http, '/api/settings/system')).flush({ items: [] });
    (await nextRequest(http, '/api/records/publishing')).flush(PUBLISHING);
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('h1')?.textContent?.trim()).toBe('System settings');
    expect(el.querySelector('.settings-layout')?.classList).toContain('single');
    expect(getComputedStyle(el.querySelector('.section-list')!).display).toBe('none');
    expect(tabs()).toEqual(['System']);
  });

  it('gives an admin the System section too', async () => {
    await setup(ADMIN);
    expect(tabs()).toEqual(['Display', 'System']);
    await open('System');
    const h = headings();
    expect(h).toContain('System');
    expect(h).toContain('Broker');
    // The editable System settings hold the risk limits: no read-only copy.
    expect(h).not.toContain('Risk policy');
    http.expectNone('/api/risk/policy');
    expect(el.textContent).toContain('Reload system settings');
  });

  it('tells an admin how to turn the assistant on while it is off (F42)', async () => {
    assistantOff.set(true);
    await setup(ADMIN);
    await open('System');
    const panel = el.querySelector('#assistant-title')!.closest('section')!;
    expect(panel.textContent).toContain('The assistant is off');
    expect(panel.textContent).toContain('restart');
    assistantOff.set(false);
    fixture.detectChanges();
    expect(el.querySelector('#assistant-title')).toBeNull();
  });

  it('heads the cost tables with their units, figures alone in the cells', async () => {
    await setup();
    await open('System');
    const table = el.querySelector('.presets table')!;
    const heads = [...table.querySelectorAll('thead th')].map((th) =>
      th.textContent?.replace(/\s+/g, ' ').trim(),
    );
    expect(heads).toEqual([
      'Asset class',
      'Fee bps',
      'Half spread bps',
      "Flat fee in the price's currency",
      'Least fee per order',
    ]);
    const crypto = [...table.querySelectorAll('tbody tr')].find((tr) =>
      tr.textContent?.includes('Crypto'),
    )!;
    expect([...crypto.querySelectorAll('td')].map((td) => td.textContent?.trim())).toEqual([
      '10',
      '5',
      '0.00',
      '0.00',
    ]);
    const first = table.querySelector('tbody tr')!;
    expect([...first.querySelectorAll('td')].at(-1)?.textContent?.trim()).toBe('1.00');
  });

  it("explains a cost preset in the reader's language", async () => {
    await setup();
    await open('System');
    const words = () => el.querySelector('.presets p.muted')?.textContent;
    expect(words()).toBe(COSTS[0].description);
    activeLanguage.set('el');
    fixture.detectChanges();
    expect(words()).toContain('Προμήθειες και spreads όπως σε έναν χρηματιστή');
  });

  it('shows the minimum of a broker schedule as the least fee', async () => {
    await setup();
    await open('System');
    const page = fixture.componentInstance as unknown as {
      costRows(p: CostModelPreset): { scope: string; least: string }[];
    };
    const ibkr: CostModelPreset = {
      name: 'ibkr_tiered',
      description: 'IBKR Pro Tiered commissions.',
      settings: {
        default: { fee_bps: 0.5, half_spread_bps: 2, fee_min: 1 },
        asset_classes: { equity: { half_spread_bps: 2, commission: 'ibkr_tiered' } },
        commissions: { ibkr_tiered: { minimum: 0.35 }, ibkr_fixed: { minimum: 1 } },
      },
    };
    expect(page.costRows(ibkr).map((r) => [r.scope, r.least])).toEqual([
      ['Default', '1.00'],
      ['Equity', '0.35'],
    ]);
  });

  it('shows one row when every asset class costs the same', async () => {
    await setup();
    await open('System');
    const page = fixture.componentInstance as unknown as {
      costRows(p: CostModelPreset): { scope: string }[];
    };
    const same: CostModelPreset = {
      name: 'zero',
      description: 'No costs.',
      settings: {
        default: { fee_bps: 0, half_spread_bps: 0, fee_flat: 0 },
        asset_classes: { crypto: { fee_bps: 0, half_spread_bps: 0, fee_flat: 0 } },
      },
    };
    expect(page.costRows(same).map((r) => r.scope)).toEqual(['Every asset class']);
  });

  it('shows the broker, data sources and cost presets', async () => {
    await setup();
    await open('System');
    const text = el.textContent ?? '';
    expect(text).not.toContain('[production');
    expect(text).toContain('Simulated');
    expect(text).toContain('Paper');
    expect(text).toContain('EODHD');
    expect(text).toContain('install the yahoo extra');
    // REQ-DATA-SRC-11: what each source's licence allows, and whom a personal plan serves (S4).
    const sources = el.querySelector('[aria-labelledby="sources-title"]')!;
    const rows = [...sources.querySelectorAll('li')].map((li) => li.textContent);
    expect(rows[0]).toContain('Personal plan');
    expect(rows[1]).toContain('Commercial plan');
    expect(sources.textContent).toContain(
      'A personal plan serves only the family on this install.',
    );
    expect(text).toContain('Realistic');
    expect(text).toContain('Crypto');
    // Alpaca status is only asked for when the broker is Alpaca.
    expect(text).not.toContain('Alpaca connection');
    http.expectOne('/api/live-prices/access').flush({
      source: 'eodhd',
      key_holder: 'Ada',
      answer: null,
      everyone: false,
      can_be_shared: true,
    });
    http.verify();
  });

  it('names a live Interactive Brokers account, never a simulated one', async () => {
    await setup(ADMIN, {
      ...BROKER,
      kind: 'ibkr',
      paper: false,
      allow_live: true,
      trades_real_money: true,
    });
    await open('System');
    const broker = el.querySelector('[aria-labelledby="broker-title"]')!.textContent ?? '';
    expect(broker).toContain('Interactive Brokers');
    expect(broker).toContain('Live');
    expect(broker).not.toContain('Simulated');
    // the keys it reports are Alpaca's
    expect(broker).not.toContain('Credentials');
    expect(el.textContent).toContain('Interactive Brokers on a live account.');
    expect(el.textContent).not.toContain('paper money only');
  });

  it('checks the Alpaca connection only when the broker is Alpaca', async () => {
    await setup(ADMIN, { ...BROKER, kind: 'alpaca', credentials_configured: true });
    await open('System');
    (await nextRequest(http, '/api/brokers/alpaca/status')).flush({
      connected: false,
      paper: true,
      error: 'missing API keys',
      account: null,
      clock: null,
    });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Not connected');
    expect(el.textContent).toContain('missing API keys');
  });
});
