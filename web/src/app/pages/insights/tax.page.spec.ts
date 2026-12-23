import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { DividendYearView, TaxSettingsView, TaxYearView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { SessionService } from '../../core/auth/session.service';
import { formatDate } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { TaxPage, localDay, taxYears } from './tax.page';

const query = (req: TestRequest) => new URL(req.request.urlWithParams, 'http://x').searchParams;

const SETTINGS: TaxSettingsView = {
  portfolio_id: 'pf_1',
  base_currency: 'USD',
  jurisdiction: 'us',
  lot_method: 'fifo',
  wash_sales: true,
  updated_at: null,
};

const YEAR: TaxYearView = {
  portfolio_id: 'pf_1',
  year: 2026,
  base_currency: 'USD',
  jurisdiction: 'us',
  short_term_gain: 200,
  long_term_gain: 500,
  wash_sale_disallowed: 0,
  estimated_tax: 139,
  disposals: 3,
  unconverted: 0,
  rates: { short_term: 0.32, long_term: 0.15 },
};

const DIVIDENDS: DividendYearView = {
  portfolio_id: 'pf_1',
  year: 2026,
  base_currency: 'EUR',
  jurisdiction: 'us',
  domicile: 'non_domiciled',
  gross: 1000,
  withholding: 150,
  net: 850,
  contribution_rate: 0.05,
  contribution: 0,
  unconverted: 0,
  dividends: [],
};

describe('TaxPage', () => {
  let fixture: ComponentFixture<TaxPage>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let allowed: boolean;
  let settings: TaxSettingsView;
  let dividends: DividendYearView;
  let year: TaxYearView;
  const reads: string[] = [];
  const reloadPortfolios = vi.fn().mockResolvedValue(undefined);
  let current: { kind: string; trading: string; live_stage?: string } | null;
  let selected: string | null;

  beforeEach(() => {
    allowed = true;
    settings = SETTINGS;
    dividends = DIVIDENDS;
    year = YEAR;
    reads.length = 0;
    reloadPortfolios.mockClear();
    current = null;
    selected = 'pf_1';
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: PortfolioContextService,
          useValue: {
            selectedId: () => selected,
            current: () => current,
            live: () => false,
            state: () => 'ready',
            noBook: () => false,
            query: () => ({ portfolio_id: 'pf_1' }),
            load: reloadPortfolios,
          },
        },
        {
          provide: SessionService,
          useValue: { can: () => allowed, whyNot: () => null, csrfToken: () => null },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  function respond(req: TestRequest): void {
    const path = new URL(req.request.urlWithParams, 'http://x').pathname;
    reads.push(path);
    if (path === '/api/tax/settings') return req.flush(settings);
    if (path === '/api/orders/fills') return req.flush(page([]));
    if (path === '/api/tax/year') return req.flush(year);
    if (path === '/api/tax/dividends') return req.flush(dividends);
    throw new Error(`unexpected ${path}`);
  }

  async function flushAll(): Promise<void> {
    for (let i = 0; i < 5; i++) {
      http.match((r) => r.method === 'GET').forEach(respond);
      await tick(5);
      fixture.detectChanges();
    }
  }

  async function render(): Promise<void> {
    fixture = TestBed.createComponent(TaxPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    await flushAll();
  }

  function radio(text: string): HTMLButtonElement {
    return [...el.querySelectorAll<HTMLButtonElement>('[role=radio]')].find(
      (b) => b.textContent?.trim() === text,
    )!;
  }

  function saveButton(): HTMLButtonElement {
    return [...el.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('Save settings'),
    )!;
  }

  it('shows the settings and saves only what changed', async () => {
    await render();
    expect(el.querySelector<HTMLInputElement>('#tax-base')!.value).toBe('USD');
    // BOOKS-X-1: the portfolio's PAPER or LIVE stamp sits next to the title.
    expect(el.querySelector('app-page-header .title-row app-book-stamp')).not.toBeNull();
    expect(radio('United States').getAttribute('aria-checked')).toBe('true');
    expect(el.textContent).toContain('Wash sale adjustment');
    expect(saveButton().disabled).toBe(true);
    // F127: a disabled Save says why.
    expect(el.textContent).toContain('No changes to save.');

    radio('Specific lots').click();
    fixture.detectChanges();
    expect(saveButton().disabled).toBe(false);
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(http, '/api/tax/settings', 'PUT');
    expect(req.request.body).toEqual({
      base_currency: 'USD',
      jurisdiction: 'us',
      lot_method: 'specific',
      wash_sales: true,
      domicile: 'non_domiciled',
    });
    settings = { ...SETTINGS, lot_method: 'specific' };
    req.flush(settings);
    await flushAll();
    expect(el.textContent).toContain('No sales yet');
  });

  it('says when and why base currency and filing place are locked (real money)', async () => {
    settings = { ...SETTINGS, locked: true };
    await render();
    const note = el.querySelector('.locked')!;
    expect(note.textContent).toContain('locked while this portfolio trades real money');
    expect(note.textContent).toContain('Broker paper');
    expect(note.querySelector('a[href="/going-live?portfolio=pf_1"]')).not.toBeNull();
    expect(el.querySelector<HTMLInputElement>('#tax-base')!.disabled).toBe(true);
    // Where you file shows as text, not as choices; the lot method can still change.
    expect(radio('European Union')).toBeUndefined();
    expect(el.textContent).toContain('United States');
    expect(radio('Specific lots')).toBeDefined();
  });

  it('says every figure is an estimate and which jurisdictions it covers (REQ-BOOKS-TAX-12)', async () => {
    settings = {
      ...SETTINGS,
      coverage: 'Federal tax on gains. State and local tax are not included.',
    };
    await render();
    expect(el.textContent).toContain('Estimates only, not a tax filing and not tax advice.');
    expect(el.querySelector('.coverage')!.textContent).toContain(
      'State and local tax are not included.',
    );
    // REQ-QUAL-I18N-7: anywhere else is said plainly to be unsupported.
    expect(el.textContent).toContain('Stonks supports only these four.');
    radio('European Union').click();
    fixture.detectChanges();
    // the coverage is the saved jurisdiction's: it hides until the change is saved
    expect(el.querySelector('.coverage')).toBeNull();
  });

  it('shows no lock note on a paper portfolio', async () => {
    await render();
    expect(el.querySelector('.locked')).toBeNull();
    expect(el.querySelector<HTMLInputElement>('#tax-base')!.disabled).toBe(false);
  });

  it('hides wash sales outside the US', async () => {
    await render();
    radio('European Union').click();
    fixture.detectChanges();
    expect(el.textContent).not.toContain('Wash sale adjustment');
  });

  it('picks the base currency from a list and asks before changing it (F80)', async () => {
    const confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(false);
    await render();
    const base = el.querySelector<HTMLSelectElement>('select#tax-base')!;
    expect([...base.options].map((o) => o.value)).toContain('EUR');
    base.value = 'EUR';
    base.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await tick();
    expect(confirm).toHaveBeenCalledTimes(1);
    expect((confirm.mock.calls[0][0] as { message: string }).message).toContain(
      'show in EUR instead of USD',
    );
    // Declined: nothing is sent.
    http.expectNone({ method: 'PUT' });
  });

  it('shows the UK matching rule instead of a lot method (REQ-BOOKS-TAX-21)', async () => {
    settings = { ...SETTINGS, lot_method: 'specific' };
    await render();
    radio('United Kingdom').click();
    fixture.detectChanges();
    expect(el.querySelector('.uk-matching')!.textContent).toContain('section 104 holding');
    expect(radio('Specific lots')).toBeUndefined();
  });

  it('downloads the tax pack of the year as a ZIP (REQ-BOOKS-TAX-22)', async () => {
    await render();
    const create = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x');
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
    const names: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      names.push(this.download);
    });
    try {
      [...el.querySelectorAll('button')]
        .find((b) => b.textContent?.includes('Tax pack (ZIP)'))!
        .click();
      const req = await nextRequest(http, '/api/tax/exports/pack');
      expect(query(req).get('year')).toBe(String(taxYears()[0]));
      req.flush(new Blob(['PK'], { type: 'application/zip' }));
      await tick(5);
      expect(names).toEqual([`stonks-tax-pack-${taxYears()[0]}.zip`]);
    } finally {
      create.mockRestore();
      revoke.mockRestore();
      click.mockRestore();
    }
  });

  it('downloads the gains file of the picked year', async () => {
    await render();
    const create = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x');
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
    const clicks: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicks.push(this.download);
    });
    try {
      const year = el.querySelector<HTMLSelectElement>('#tax-year')!;
      year.value = String(taxYears()[1]);
      year.dispatchEvent(new Event('change'));
      fixture.detectChanges();
      // The picked year's dividend figures load first.
      await flushAll();
      [...el.querySelectorAll('button')]
        .find((b) => b.textContent?.includes('Realized gains CSV'))!
        .click();
      const req = await nextRequest(http, '/api/tax/exports/gains');
      expect(query(req).get('year')).toBe(String(taxYears()[1]));
      expect(query(req).get('portfolio_id')).toBe('pf_1');
      req.flush(new Blob(['ticker\n'], { type: 'text/csv' }));
      await tick(5);
      expect(clicks).toEqual([`stonks-tax-gains-${taxYears()[1]}.csv`]);
    } finally {
      create.mockRestore();
      revoke.mockRestore();
      click.mockRestore();
    }
  });

  it('downloads the open lots on the picked day (13.12)', async () => {
    await render();
    const create = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:x');
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
    const clicks: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicks.push(this.download);
    });
    try {
      const day = el.querySelector<HTMLInputElement>('#tax-lots-day')!;
      expect(day.value).toBe(localDay(new Date()));
      expect(el.querySelector('label[for="tax-lots-day"]')?.textContent).toContain('Open lots on');
      day.value = '2026-06-30';
      day.dispatchEvent(new Event('change'));
      fixture.detectChanges();
      [...el.querySelectorAll('button')]
        .find((b) => b.textContent?.includes('Open lots CSV'))!
        .click();
      const req = await nextRequest(http, '/api/tax/exports/lots');
      expect(query(req).get('as_of')).toBe('2026-06-30');
      expect(query(req).get('portfolio_id')).toBe('pf_1');
      req.flush(new Blob(['ticker\n'], { type: 'text/csv' }));
      await tick(5);
      expect(clicks).toEqual(['stonks-tax-lots-2026-06-30.csv']);
    } finally {
      create.mockRestore();
      revoke.mockRestore();
      click.mockRestore();
    }
  });

  it('writes a local day as YYYY-MM-DD', () => {
    expect(localDay(new Date(2026, 0, 5))).toBe('2026-01-05');
  });

  it('shows a viewer the settings as text, with no control (REQ-BOOKS-ROLE-2)', async () => {
    allowed = false;
    await render();
    expect(el.querySelector('form')).toBeNull();
    expect(saveButton()).toBeUndefined();
    const facts = el.querySelector('app-tax-settings-view')!.textContent ?? '';
    expect(facts).toContain('USD');
    expect(facts).toContain('United States');
    expect(facts).toContain('Oldest first (FIFO)');
    expect(facts).toContain('Wash sale adjustment');
    // The yearly files are reading, so they stay.
    expect(el.textContent).toContain('Realized gains CSV');
  });

  it('offers this year and the five before it', () => {
    expect(taxYears(new Date('2026-03-01T00:00:00Z'))).toEqual([
      2026, 2025, 2024, 2023, 2022, 2021,
    ]);
  });
  it('asks for no estimate before a portfolio is known', async () => {
    selected = null;
    fixture = TestBed.createComponent(TaxPage);
    fixture.detectChanges();
    await tick(5);
    const asked = http.match(() => true).map((r) => r.request.url.split('?')[0]);
    expect(asked).not.toContain('/api/tax/year');
  });

  it('shows the tax owed this year', async () => {
    await render();
    const card = el.querySelector('app-tax-year-card')!;
    expect(card.textContent).toContain('Tax owed this year');
    expect(card.textContent).toContain('$139.00');
    expect(card.textContent).toContain('3 sales in 2026');
    expect(card.textContent).toContain('Short term 32%, long term 15%');
    // Sales close their oldest shares first: no Specific lots panel to repeat it.
    expect(el.textContent).not.toContain('Save "Specific lots" above');
  });

  it('shows the Defence contribution on dividends under Cyprus (REQ-BOOKS-TAX-26)', async () => {
    settings = { ...SETTINGS, base_currency: 'EUR', jurisdiction: 'cy' };
    dividends = { ...DIVIDENDS, jurisdiction: 'cy', domicile: 'domiciled', contribution: 50 };
    await render();
    const figures = el.querySelector('dl.dividends')!;
    expect(figures.textContent).toContain('Dividends 2026');
    expect(figures.textContent).toContain('Defence contribution (5');
    expect(figures.textContent).toContain('€50.00');
    expect(el.textContent).not.toContain('Non-domiciled: no Special Defence Contribution');
  });

  it('says a non-domiciled owner pays no Defence contribution', async () => {
    settings = { ...SETTINGS, base_currency: 'EUR', jurisdiction: 'cy' };
    dividends = { ...DIVIDENDS, jurisdiction: 'cy' };
    await render();
    expect(el.textContent).toContain(
      'Non-domiciled: no Special Defence Contribution on dividends.',
    );
  });

  it('shows no dividend figures outside Cyprus', async () => {
    await render();
    expect(el.querySelector('dl.dividends')).toBeNull();
  });

  it('says the tax is what it would be on a paper portfolio', async () => {
    current = { kind: 'simulated', trading: 'paper', live_stage: 'sim_paper' };
    await render();
    const card = el.querySelector('app-tax-year-card')!;
    expect(card.textContent).toContain('Tax if this were real');
    expect(card.textContent).not.toContain('Tax owed this year');
  });

  function save(): void {
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
  }

  it('reads the estimate and the dividends again after a save (REQ-BOOKS-ST-4)', async () => {
    await render();
    radio('European Union').click();
    fixture.detectChanges();
    save();
    const put = await nextRequest(http, '/api/tax/settings', 'PUT');
    reads.length = 0;
    settings = { ...SETTINGS, jurisdiction: 'eu' };
    year = { ...YEAR, estimated_tax: 77 };
    put.flush(settings);
    await flushAll();
    expect(reads).toEqual(
      expect.arrayContaining(['/api/tax/settings', '/api/tax/year', '/api/tax/dividends']),
    );
    expect(el.querySelector('app-tax-year-card')!.textContent).toContain('$77.00');
    // Same currency: the portfolio list did not change.
    expect(reloadPortfolios).not.toHaveBeenCalled();
  });

  it('reads the portfolio again when its base currency changed (REQ-BOOKS-ST-4)', async () => {
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    await render();
    const base = el.querySelector<HTMLSelectElement>('select#tax-base')!;
    base.value = 'EUR';
    base.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    save();
    settings = { ...SETTINGS, base_currency: 'EUR' };
    (await nextRequest(http, '/api/tax/settings', 'PUT')).flush(settings);
    await flushAll();
    expect(reloadPortfolios).toHaveBeenCalledWith(true);
  });

  it('keeps the typed settings and says why a save failed (REQ-BOOKS-ST-5)', async () => {
    await render();
    radio('Specific lots').click();
    fixture.detectChanges();
    save();
    (await nextRequest(http, '/api/tax/settings', 'PUT')).flush(
      { title: 'x', status: 422, detail: 'No rate for CHF.' },
      { status: 422, statusText: 'Unprocessable' },
    );
    await flushAll();
    expect(el.querySelector('app-write-error [role=alert]')?.textContent).toBe(
      'No rate for CHF. Check the form and try again.',
    );
    expect(radio('Specific lots').getAttribute('aria-checked')).toBe('true');
    expect(saveButton().disabled).toBe(false);
    // Once, beside the button: no toast repeats it.
    expect(TestBed.inject(ToastService).toasts()).toEqual([]);
  });

  it('marks partial and stale tax figures (REQ-BOOKS-ST-2, REQ-BOOKS-ST-3)', async () => {
    settings = { ...SETTINGS, base_currency: 'EUR', jurisdiction: 'cy' };
    year = { ...YEAR, unconverted: 3, fx_stale_day: '2026-10-01' };
    dividends = { ...DIVIDENDS, jurisdiction: 'cy', unconverted: 1, fx_stale_day: '2026-10-02' };
    await render();
    const partial = [...el.querySelectorAll('app-left-out-note')].map((n) => n.textContent);
    expect(partial[0]).toContain('3 sales are left out: no exchange rate converts them.');
    expect(partial[1]).toContain('1 dividend is left out: no exchange rate converts it.');
    const stale = [...el.querySelectorAll('app-stale-note')].map((n) => n.textContent);
    expect(stale[0]).toContain(`As of ${formatDate('2026-10-01')}`);
    expect(stale[1]).toContain(`As of ${formatDate('2026-10-02')}`);
  });

  it('says when sales are left out for an unknown cost (REQ-BOOKS-TAX-27)', async () => {
    year = { ...YEAR, cost_unknown: 2 };
    await render();
    const notes = [...el.querySelectorAll('app-left-out-note')].map((n) => n.textContent);
    expect(notes[0]).toContain(
      '2 sales are left out: their cost is unknown. Import the trades that bought them.',
    );
  });

  it('retries only the dividends when they fail (REQ-BOOKS-X-5)', async () => {
    fixture = TestBed.createComponent(TaxPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    expect(el.querySelector('app-loading-state')).not.toBeNull();
    const path = (r: TestRequest) => new URL(r.request.urlWithParams, 'http://x').pathname;
    for (let i = 0; i < 5; i++) {
      for (const r of http.match(() => true))
        if (path(r) === '/api/tax/dividends')
          r.flush({ detail: 'busy' }, { status: 503, statusText: 'Unavailable' });
        else respond(r);
      await tick(5);
      fixture.detectChanges();
    }
    expect(el.querySelector('app-tax-year-card')!.textContent).toContain('$139.00');
    const failed = el.querySelectorAll<HTMLElement>('app-error-state');
    expect(failed).toHaveLength(1);
    reads.length = 0;
    failed[0].querySelector('button')!.click();
    await flushAll();
    expect(reads).toEqual(['/api/tax/dividends']);
    expect(el.querySelector('app-error-state')).toBeNull();
  });
});
