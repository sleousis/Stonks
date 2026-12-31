import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import type { ComponentFixture } from '@angular/core/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { StatementPreview } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { TRADER, problem } from '../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../testing/http';
import { DEGIRO_PRESETS } from './connections.fixtures';
import { StatementImportPage } from './statement-import.page';

const CSV = 'Date,Action,Symbol,Quantity,Amount\n2026-01-05,BUY,AAPL,10,-1900\n';

const PREVIEW: StatementPreview = {
  headers: ['Date', 'Action', 'Symbol', 'Quantity', 'Amount'],
  mapping: {
    date: 'Date',
    type: 'Action',
    symbol: 'Symbol',
    quantity: 'Quantity',
    amount: 'Amount',
    types: { BUY: 'trade' },
    sell_values: ['SELL'],
    default_currency: 'USD',
  },
  guessed: true,
  rows: [
    {
      line: 2,
      status: 'new',
      kind: 'trade',
      day: '2026-01-05',
      symbol: 'AAPL',
      ticker: 'AAPL.US',
      quantity: 10,
      amount: -1900,
      currency: 'USD',
    },
  ],
  total: 1,
  new: 1,
  duplicate: 0,
  skipped: 0,
  first_date: '2026-01-05',
  last_date: '2026-01-05',
  unmapped: [],
};

describe('StatementImportPage', () => {
  let http: HttpTestingController;
  const confirm = vi.fn();
  const reloadPortfolios = vi.fn().mockResolvedValue(undefined);

  beforeEach(async () => {
    confirm.mockReset();
    reloadPortfolios.mockClear();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ConfirmService, useValue: { confirm } },
        { provide: PortfolioContextService, useValue: { load: reloadPortfolios } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(TRADER);
    await loading;
  });

  afterEach(() => http.verify());

  async function render(imports: unknown[] = [], preset?: string, mappings: unknown[] = []) {
    const fixture = TestBed.createComponent(StatementImportPage);
    if (preset) fixture.componentRef.setInput('preset', preset);
    fixture.detectChanges();
    (await nextRequest(http, '/api/statement-imports')).flush(page(imports));
    (await nextRequest(http, '/api/statement-imports/mappings')).flush(mappings);
    (await nextRequest(http, '/api/statement-imports/presets')).flush(DEGIRO_PRESETS);
    await tick();
    fixture.detectChanges();
    return fixture;
  }

  async function pick(
    fixture: ComponentFixture<StatementImportPage>,
    text = CSV,
    name = 'jan.csv',
  ) {
    const root = fixture.nativeElement as HTMLElement;
    const input = root.querySelector('#imp-file') as HTMLInputElement;
    const file = new File([text], name, { type: 'text/csv' });
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new Event('change'));
    await tick(5);
    const field = root.querySelector('#imp-name') as HTMLInputElement;
    field.value = 'Old broker';
    field.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function button(root: HTMLElement, text: string): HTMLButtonElement {
    const b = [...root.querySelectorAll('button')].find((x) => x.textContent?.includes(text));
    if (!b) throw new Error(`no "${text}" button`);
    return b;
  }

  it('previews with a guessed mapping, then imports the new rows', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    // BOOKS-X-1: an imported statement is real money Stonks only reads.
    expect(
      root
        .querySelector('app-page-header .title-row app-mode-stamp .stamp')
        ?.getAttribute('data-mode'),
    ).toBe('read-only');
    await pick(fixture);
    button(root, 'Preview').click();
    const pre = await nextRequest(http, '/api/statement-imports/preview', 'POST');
    expect(pre.request.body).toMatchObject({
      content: CSV,
      filename: 'jan.csv',
      new_portfolio: 'Old broker',
    });
    expect(pre.request.body.mapping).toBeUndefined();
    // A long file says it is being read (REQ-BOOKS-IMP-17).
    fixture.detectChanges();
    expect(button(root, 'Reading…').getAttribute('aria-disabled')).toBe('true');
    pre.flush(PREVIEW);
    await tick();
    fixture.detectChanges();
    expect(root.textContent).toContain('A first guess from the headers');
    const jan5 = formatDate('2026-01-05');
    expect(root.textContent).toContain(`1 new, 0 already imported, 0 skipped, ${jan5} to ${jan5}.`);
    expect((root.querySelector('#imp-col-symbol') as HTMLSelectElement).value).toBe('Symbol');
    // The expert fields wait under More options while nothing was skipped.
    const more = root.querySelector('details.more') as HTMLDetailsElement;
    expect(more.open).toBe(false);
    expect(more.querySelector('#imp-types')).not.toBeNull();
    // After a good preview the import is the main action.
    expect(button(root, 'Import 1 new row').classList).toContain('btn-primary');
    expect(button(root, 'Preview again').classList).not.toContain('btn-primary');

    button(root, 'Import 1 new row').click();
    const commit = await nextRequest(http, '/api/statement-imports', 'POST');
    expect(commit.request.body.mapping).toMatchObject({ date: 'Date', types: { BUY: 'trade' } });
    commit.flush({
      id: 'imp_1',
      portfolio_id: 'pf_1',
      portfolio_name: 'Old broker',
      filename: 'jan.csv',
      rows_total: 1,
      rows_added: 1,
      rows_duplicate: 0,
      rows_skipped: 0,
      first_date: '2026-01-05',
      last_date: '2026-01-05',
      created_at: '2026-09-28T10:00:00Z',
      undone_at: null,
    });
    (await nextRequest(http, '/api/statement-imports')).flush(
      page([
        {
          id: 'imp_1',
          portfolio_id: 'pf_1',
          portfolio_name: 'Old broker',
          filename: 'jan.csv',
          rows_total: 1,
          rows_added: 1,
          rows_duplicate: 0,
          rows_skipped: 0,
          first_date: '2026-01-05',
          last_date: '2026-01-05',
          created_at: '2026-09-28T10:00:00Z',
          undone_at: null,
        },
      ]),
    );
    await tick();
    fixture.detectChanges();
    expect(root.textContent).toContain('Old broker: 1 added');
  });

  it('shows a header and mapping holding markup as text, never as HTML', async () => {
    // REQ-BOOKS-SEC-1: a script payload in a file or its mapping never runs.
    const payload = '<img src=x onerror="window.__xss=1"><script>window.__xss=1</script>';
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    await pick(fixture);
    button(root, 'Preview').click();
    (await nextRequest(http, '/api/statement-imports/preview', 'POST')).flush({
      ...PREVIEW,
      headers: [payload, ...PREVIEW.headers],
      mapping: { ...PREVIEW.mapping, symbol: payload, types: { [payload]: 'trade' } },
      unmapped: [payload],
      rows: [{ ...PREVIEW.rows[0], symbol: payload, ticker: null }],
    });
    await tick();
    fixture.detectChanges();
    const symbol = root.querySelector('#imp-col-symbol') as HTMLSelectElement;
    expect(symbol.value).toBe(payload);
    expect(symbol.selectedOptions[0].textContent?.trim()).toBe(payload);
    expect((root.querySelector('#imp-types') as HTMLInputElement).value).toContain(payload);
    expect(root.querySelector('img[src="x"], script')).toBeNull();
    expect((window as unknown as { __xss?: number }).__xss).toBeUndefined();
  });

  it('offers dates and exchanges as examples to pick, and opens More options on skipped rows', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    await pick(fixture);
    button(root, 'Preview').click();
    (await nextRequest(http, '/api/statement-imports/preview', 'POST')).flush({
      ...PREVIEW,
      skipped: 1,
    });
    await tick();
    fixture.detectChanges();
    expect((root.querySelector('details.more') as HTMLDetailsElement).open).toBe(true);
    const dates = root.querySelector('#imp-datefmt') as HTMLSelectElement;
    expect(dates.tagName).toBe('SELECT');
    expect([...dates.options].map((o) => o.textContent?.trim())).toContain('31/12/2025');
    const where = root.querySelector('#imp-exchange') as HTMLSelectElement;
    expect(where.tagName).toBe('SELECT');
    expect([...where.options].map((o) => o.textContent?.trim())).toContain('London');
  });

  it('says where duplicate rows already are, with no empty import button', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    await pick(fixture);
    button(root, 'Preview').click();
    (await nextRequest(http, '/api/statement-imports/preview', 'POST')).flush({
      ...PREVIEW,
      new: 0,
      duplicate: 6,
      first_date: null,
      last_date: null,
      duplicates_in: {
        portfolio_id: 'pf_9',
        portfolio_name: 'DEGIRO',
        import_id: 'imp_9',
        imported_on: '2026-10-10',
      },
    });
    await tick();
    fixture.detectChanges();
    expect(root.textContent).toContain(
      `These rows are already in DEGIRO (imported ${formatDate('2026-10-10')}). Pick An earlier import to add to it, or undo that import first.`,
    );
    expect(root.textContent).toContain('0 new, 6 already imported, 0 skipped.');
    expect(root.textContent).not.toContain('skipped ,');
    expect(
      [...root.querySelectorAll('button')].some((b) => b.textContent?.includes('Import 0')),
    ).toBe(false);
  });

  it('never imports settings other than the previewed ones', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    await pick(fixture);
    button(root, 'Preview').click();
    (await nextRequest(http, '/api/statement-imports/preview', 'POST')).flush(PREVIEW);
    await tick();
    fixture.detectChanges();
    const name = root.querySelector('#imp-name') as HTMLInputElement;
    name.value = 'Another broker';
    name.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    button(root, 'Import 1 new row').click();
    await tick();
    fixture.detectChanges();
    http.expectNone({ method: 'POST', url: '/api/statement-imports' });
    expect(root.textContent).toContain('Preview again');
  });

  it('drops a preview when the portfolio or currency changes while it is read', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    await pick(fixture);
    button(root, 'Preview').click();
    const pre = await nextRequest(http, '/api/statement-imports/preview', 'POST');
    const currency = root.querySelector('#imp-ccy') as HTMLSelectElement;
    currency.value = 'EUR';
    currency.dispatchEvent(new Event('change'));
    pre.flush(PREVIEW);
    await tick();
    fixture.detectChanges();
    // The rows were read in dollars: nothing to import until they are read again.
    expect(root.textContent).not.toContain('Import 1 new row');
    expect(root.querySelector('[role="alert"]')?.textContent).toContain(
      'The settings changed since the preview. Preview again.',
    );
    button(root, 'Preview').click();
    const again = await nextRequest(http, '/api/statement-imports/preview', 'POST');
    expect(again.request.body.currency).toBe('EUR');
    again.flush(PREVIEW);
    await tick();
    fixture.detectChanges();
    button(root, 'Import 1 new row').click();
    const commit = await nextRequest(http, '/api/statement-imports', 'POST');
    expect(commit.request.body.currency).toBe('EUR');
    commit.flush(IMPORTED);
    (await nextRequest(http, '/api/statement-imports')).flush(page([]));
    await tick();
  });

  it("never shows one file's rows under another file's name", async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    await pick(fixture);
    button(root, 'Preview').click();
    const pre = await nextRequest(http, '/api/statement-imports/preview', 'POST');
    const input = root.querySelector('#imp-file') as HTMLInputElement;
    const other = new File([CSV.replace('AAPL', 'MSFT')], 'feb.csv', { type: 'text/csv' });
    Object.defineProperty(input, 'files', { value: [other], configurable: true });
    input.dispatchEvent(new Event('change'));
    await tick(5);
    pre.flush(PREVIEW);
    await tick();
    fixture.detectChanges();
    expect(root.querySelector('.drop')?.textContent).toContain('feb.csv');
    expect(root.textContent).not.toContain('AAPL.US');
    expect(root.textContent).not.toContain('Import 1 new row');
  });

  it('imports with the day the preview used, not one left from an earlier file', async () => {
    const fixture = await render([], 'degiro_portfolio');
    const root = fixture.nativeElement as HTMLElement;
    await pick(fixture, DEGIRO_CSV, 'Portfolio.csv');
    const day = root.querySelector('#imp-asof') as HTMLInputElement;
    day.value = '2025-06-10';
    day.dispatchEvent(new Event('input'));
    const select = root.querySelector('#imp-preset') as HTMLSelectElement;
    select.value = 'auto';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(root.querySelector('#imp-asof')).toBeNull();
    button(root, 'Preview').click();
    const pre = await nextRequest(http, '/api/statement-imports/preview', 'POST');
    expect(pre.request.body.as_of).toBeUndefined();
    pre.flush({ ...DEGIRO_PREVIEW, preset: 'degiro_portfolio', kind: 'holdings' });
    await tick();
    fixture.detectChanges();
    expect((root.querySelector('#imp-asof') as HTMLInputElement).value).toBe('');
    button(root, 'Import 1 new row').click();
    const commit = await nextRequest(http, '/api/statement-imports', 'POST');
    expect(commit.request.body.as_of).toBeUndefined();
    commit.flush(IMPORTED);
    (await nextRequest(http, '/api/statement-imports')).flush(page([]));
    await tick();
  });

  it('shows a refusal where the trader is looking', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    await pick(fixture);
    button(root, 'Preview').click();
    (await nextRequest(http, '/api/statement-imports/preview', 'POST')).flush(
      problem(422, "no column named 'When' in the CSV"),
      { status: 422, statusText: 'Unprocessable Entity' },
    );
    await tick();
    fixture.detectChanges();
    expect(root.querySelector('[role="alert"]')?.textContent).toContain("No column named 'When'");
  });

  it('says a failed import wrote nothing and keeps Import as the retry', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    await pick(fixture);
    button(root, 'Preview').click();
    (await nextRequest(http, '/api/statement-imports/preview', 'POST')).flush(PREVIEW);
    await tick();
    fixture.detectChanges();
    button(root, 'Import 1 new row').click();
    (await nextRequest(http, '/api/statement-imports', 'POST')).flush(
      problem(500, 'Something went wrong on our side.'),
      { status: 500, statusText: 'Internal Server Error' },
    );
    await tick();
    fixture.detectChanges();
    const alert = root.querySelector('[role="alert"]')?.textContent ?? '';
    expect(alert).toContain('Nothing was imported, so you can import again.');
    expect(button(root, 'Import 1 new row').disabled).toBe(false);
  });

  it('undoes an import after asking', async () => {
    confirm.mockResolvedValue(true);
    const fixture = await render([
      {
        id: 'imp_1',
        portfolio_id: 'pf_1',
        portfolio_name: 'Old broker',
        filename: 'jan.csv',
        rows_total: 1,
        rows_added: 1,
        rows_duplicate: 0,
        rows_skipped: 0,
        first_date: null,
        last_date: null,
        created_at: '2026-09-28T10:00:00Z',
        undone_at: null,
      },
    ]);
    const root = fixture.nativeElement as HTMLElement;
    (root.querySelector('button[aria-label="Undo the import of jan.csv"]') as HTMLElement).click();
    (await nextRequest(http, '/api/statement-imports/imp_1/undo-check')).flush({
      import_id: 'imp_1',
      effects: [],
    });
    await tick();
    const undo = await nextRequest(http, '/api/statement-imports/imp_1/undo', 'POST');
    expect(undo.request.urlWithParams).not.toContain('confirm');
    undo.flush({});
    (await nextRequest(http, '/api/statement-imports')).flush(page([]));
    await tick();
    fixture.detectChanges();
    expect(confirm).toHaveBeenCalledOnce();
    expect(root.textContent).toContain('No imports yet');
    // REQ-BOOKS-ST-4: the portfolio list is read again too.
    expect(reloadPortfolios).toHaveBeenCalledWith(true);
  });

  it('names what else an undo changes and confirms it (REQ-BOOKS-IMP-16)', async () => {
    confirm.mockResolvedValue(true);
    const row = {
      portfolio_id: 'pf_1',
      portfolio_name: 'Old broker',
      rows_total: 2,
      rows_added: 2,
      rows_duplicate: 0,
      rows_skipped: 0,
      first_date: null,
      last_date: null,
      created_at: '2026-09-28T10:00:00Z',
      undone_at: null,
    };
    const fixture = await render([
      { ...row, id: 'imp_2', filename: 'feb.csv' },
      { ...row, id: 'imp_1', filename: 'jan.csv' },
    ]);
    const root = fixture.nativeElement as HTMLElement;
    (root.querySelector('button[aria-label="Undo the import of jan.csv"]') as HTMLElement).click();
    (await nextRequest(http, '/api/statement-imports/imp_1/undo-check')).flush({
      import_id: 'imp_1',
      effects: [
        { kind: 'later_import', rows: 2, message: 'x', import_id: 'imp_2' },
        { kind: 'journal_review', rows: 1, message: 'y' },
      ],
    });
    await tick();
    const asked = confirm.mock.calls[0][0];
    expect(asked.message).toContain('The later import feb.csv skipped 2 of these rows');
    expect(asked.message).toContain('A journal review is on a trade this import opened.');
    expect(asked.confirmLabel).toBe('Undo anyway');
    const undo = await nextRequest(http, '/api/statement-imports/imp_1/undo', 'POST');
    expect(undo.request.urlWithParams).toContain('confirm=true');
    undo.flush({});
    (await nextRequest(http, '/api/statement-imports')).flush(page([]));
    await tick();
  });

  it('saves the mapping under a name and says when a saved one read the file', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    await pick(fixture);
    button(root, 'Preview').click();
    (await nextRequest(http, '/api/statement-imports/preview', 'POST')).flush({
      ...PREVIEW,
      guessed: false,
      saved_mapping: { id: 'map_1', name: 'Old broker' },
    });
    await tick();
    fixture.detectChanges();
    expect(root.textContent).toContain('Read with your saved mapping Old broker.');
    const name = root.querySelector('#imp-map-name') as HTMLInputElement;
    name.value = 'Broker B';
    name.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    button(root, 'Save mapping').click();
    const saved = await nextRequest(http, '/api/statement-imports/mappings', 'POST');
    expect(saved.request.body).toMatchObject({
      name: 'Broker B',
      headers: PREVIEW.headers,
      mapping: { date: 'Date', type: 'Action' },
    });
    saved.flush({
      id: 'map_2',
      name: 'Broker B',
      headers: PREVIEW.headers,
      mapping: PREVIEW.mapping,
      created_at: '2026-12-12T10:00:00Z',
      updated_at: '2026-12-12T10:00:00Z',
      last_used_at: null,
    });
    (await nextRequest(http, '/api/statement-imports/mappings')).flush([]);
    await tick();
    fixture.detectChanges();
    expect(root.textContent).toContain('Read with your saved mapping Broker B.');
  });

  it('lists the saved mappings and deletes one after asking', async () => {
    confirm.mockResolvedValue(true);
    const saved = { id: 'map_1', name: 'Broker B', headers: ['Date', 'Action'] };
    const fixture = await render([], undefined, [saved]);
    const root = fixture.nativeElement as HTMLElement;
    expect(root.textContent).toContain('Saved mappings');
    expect(root.textContent).toContain('Date, Action');
    (root.querySelector('button[aria-label="Delete Broker B"]') as HTMLElement).click();
    (await nextRequest(http, '/api/statement-imports/mappings/map_1', 'DELETE')).flush(null);
    (await nextRequest(http, '/api/statement-imports/mappings')).flush([]);
    await tick();
    fixture.detectChanges();
    expect(root.textContent).not.toContain('Saved mappings');
  });

  it('reads a DEGIRO export without a mapping and shows what it left out', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    await pick(fixture, DEGIRO_CSV, 'Transactions.csv');
    button(root, 'Preview').click();
    const pre = await nextRequest(http, '/api/statement-imports/preview', 'POST');
    // "Find out from the headers": no preset and no mapping sent
    expect(pre.request.body.preset).toBeUndefined();
    expect(pre.request.body.mapping).toBeUndefined();
    pre.flush(DEGIRO_PREVIEW);
    await tick();
    fixture.detectChanges();
    expect(root.textContent).toContain('Read as DEGIRO Transactions, Dutch.');
    expect(root.textContent).toContain('Trades are in the account currency');
    expect(root.textContent).toContain('BE0974293251 (ANHEUSER-BUSCH INBEV)');
    // nothing to map
    expect(root.querySelector('#imp-col-date')).toBeNull();
    button(root, 'Import 1 new row').click();
    const commit = await nextRequest(http, '/api/statement-imports', 'POST');
    expect(commit.request.body.mapping).toBeUndefined();
    commit.flush({ ...IMPORTED, preset: 'degiro_transactions' });
    (await nextRequest(http, '/api/statement-imports')).flush(page([]));
    await tick();
  });

  it('opens with a preset from the link and asks the day of a Portfolio export', async () => {
    const fixture = await render([], 'degiro_portfolio');
    const root = fixture.nativeElement as HTMLElement;
    const select = root.querySelector('#imp-preset') as HTMLSelectElement;
    expect(select.value).toBe('degiro_portfolio');
    expect(root.textContent).toContain('open Portfolio and choose Export');
    await pick(fixture, DEGIRO_CSV, 'Portfolio.csv');
    const day = root.querySelector('#imp-asof') as HTMLInputElement;
    day.value = '2025-06-10';
    day.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    button(root, 'Preview').click();
    const pre = await nextRequest(http, '/api/statement-imports/preview', 'POST');
    expect(pre.request.body).toMatchObject({ preset: 'degiro_portfolio', as_of: '2025-06-10' });
    pre.flush({ ...DEGIRO_PREVIEW, preset: 'degiro_portfolio', kind: 'holdings' });
    await tick();
    fixture.detectChanges();
    // another broker: back to mapping the columns
    select.value = 'none';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(root.querySelector('#imp-asof')).toBeNull();
    button(root, 'Preview').click();
    const again = await nextRequest(http, '/api/statement-imports/preview', 'POST');
    expect(again.request.body.preset).toBe('none');
    again.flush(PREVIEW);
    await tick();
  });

  it('says what Preview still needs while it is off (F140)', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    const preview = button(root, 'Preview');
    expect(preview.disabled).toBe(true);
    expect(root.querySelector('#imp-preview-why')?.textContent).toContain('Pick a CSV file first.');
    expect(preview.getAttribute('aria-describedby')).toBe('imp-preview-why');
    const input = root.querySelector('#imp-file') as HTMLInputElement;
    Object.defineProperty(input, 'files', {
      value: [new File([CSV], 'jan.csv', { type: 'text/csv' })],
    });
    input.dispatchEvent(new Event('change'));
    await tick(5);
    fixture.detectChanges();
    expect(root.querySelector('#imp-preview-why')?.textContent).toContain(
      'Name the new portfolio.',
    );
    // The drop zone names the picked file.
    expect(root.querySelector('.drop')?.textContent).toContain('jan.csv');
  });

  it('picks the currency from a list and labels where it imports into (F140)', async () => {
    const fixture = await render();
    const root = fixture.nativeElement as HTMLElement;
    const ccy = root.querySelector('select#imp-ccy') as HTMLSelectElement;
    expect(ccy.value).toBe('USD');
    expect([...ccy.options].map((o) => o.value)).toContain('EUR');
    expect(root.textContent).toContain('Import into');
  });

  it("shows a broker's export steps once its file is picked (F95)", async () => {
    const fixture = await render([], 'degiro_transactions');
    const root = fixture.nativeElement as HTMLElement;
    const steps = [...root.querySelectorAll('app-export-steps ol.exports > li strong')].map((x) =>
      x.textContent?.trim(),
    );
    expect(steps).toEqual([
      'Transactions (your trades)',
      'Account statement (dividends, fees, cash in and out)',
      "Portfolio (optional, today's holdings)",
    ]);
    expect(root.querySelector('app-export-steps li.current')?.textContent).toContain(
      'Transactions',
    );
    const select = root.querySelector('#imp-preset') as HTMLSelectElement;
    select.value = 'auto';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(root.querySelector('app-export-steps')).toBeNull();
  });

  it('says beside the list why an undo failed (REQ-BOOKS-ST-5)', async () => {
    confirm.mockResolvedValue(true);
    const fixture = await render([
      {
        id: 'imp_1',
        portfolio_id: 'pf_1',
        portfolio_name: 'Old broker',
        filename: 'jan.csv',
        rows_total: 1,
        rows_added: 1,
        rows_duplicate: 0,
        rows_skipped: 0,
        first_date: null,
        last_date: null,
        created_at: '2026-09-28T10:00:00Z',
        undone_at: null,
      },
    ]);
    const root = fixture.nativeElement as HTMLElement;
    (root.querySelector('button[aria-label="Undo the import of jan.csv"]') as HTMLElement).click();
    (await nextRequest(http, '/api/statement-imports/imp_1/undo-check')).flush({
      import_id: 'imp_1',
      effects: [],
    });
    await tick();
    (await nextRequest(http, '/api/statement-imports/imp_1/undo', 'POST')).flush(
      problem(409, 'A later import needs these rows.'),
      { status: 409, statusText: 'Conflict' },
    );
    await tick();
    fixture.detectChanges();
    expect(root.querySelector('app-write-error [role=alert]')?.textContent).toBe(
      'A later import needs these rows. Reload the page to see where it stands, then try again.',
    );
    expect(root.textContent).toContain('jan.csv');
    expect(TestBed.inject(ToastService).toasts()).toEqual([]);
    expect(reloadPortfolios).not.toHaveBeenCalled();
  });
});

const DEGIRO_CSV =
  'Datum,Tijd,Product,ISIN,Beurs,Uitvoeringsplaats,Aantal,Koers,,Lokale waarde,,Waarde EUR,' +
  'Wisselkoers,AutoFX Kosten,Transactiekosten en/of kosten van derden EUR,Totaal EUR,Order ID,\n';

const DEGIRO_PREVIEW: StatementPreview = {
  headers: ['Datum', 'Tijd', 'Product', 'ISIN'],
  mapping: null,
  guessed: false,
  preset: 'degiro_transactions',
  preset_label: 'DEGIRO Transactions',
  locale: 'nl',
  kind: 'activities',
  notes: ['Trades are in the account currency: the price is the value per share.'],
  rows: [
    {
      line: 2,
      status: 'new',
      kind: 'trade',
      day: '2025-03-17',
      symbol: 'BE0974293251',
      ticker: null,
      quantity: 2,
      amount: -114.7,
      currency: 'EUR',
    },
  ],
  total: 1,
  new: 1,
  duplicate: 0,
  skipped: 0,
  first_date: '2025-03-17',
  last_date: '2025-03-17',
  unmapped: ['BE0974293251 (ANHEUSER-BUSCH INBEV)'],
};

const IMPORTED = {
  id: 'imp_2',
  portfolio_id: 'pf_2',
  portfolio_name: 'Old broker',
  filename: 'Transactions.csv',
  rows_total: 1,
  rows_added: 1,
  rows_duplicate: 0,
  rows_skipped: 0,
  first_date: '2025-03-17',
  last_date: '2025-03-17',
  created_at: '2026-09-29T10:00:00Z',
  undone_at: null,
};
