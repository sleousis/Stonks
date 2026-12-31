import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { csvName } from '../../api/exports.service';
import { provideApi } from '../../api/provide-api';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, tick } from '../../../testing/http';
import { ExportButton, saveFile } from './export-button';

describe('ExportButton', () => {
  let http: HttpTestingController;
  let clicked: string[];

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
    clicked = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push(this.download);
    });
    URL.createObjectURL = vi.fn(() => 'blob:csv');
    URL.revokeObjectURL = vi.fn();
  });

  afterEach(() => {
    http.verify();
    vi.restoreAllMocks();
  });

  function render(kind: 'orders' | 'lab-trials' | 'universe-members', runId: string | null = null) {
    const fixture = TestBed.createComponent(ExportButton);
    fixture.componentRef.setInput('kind', kind);
    fixture.componentRef.setInput('runId', runId);
    fixture.detectChanges();
    return fixture;
  }

  it('downloads the CSV over the API and saves it as a file', async () => {
    vi.spyOn(TestBed.inject(PortfolioContextService), 'query').mockReturnValue({
      portfolio_id: 'pf_1',
    });
    const fixture = render('orders');
    const button: HTMLButtonElement = fixture.nativeElement.querySelector('button');
    expect(button.textContent).toContain('Download CSV');
    button.click();
    const req = await nextRequest(http, '/api/exports/orders');
    expect(req.request.responseType).toBe('blob');
    expect(req.request.urlWithParams).toContain('portfolio_id=pf_1');
    req.flush(new Blob(['client_id\r\n'], { type: 'text/csv' }));
    await tick(5);
    expect(clicked).toEqual([csvName('orders', 'pf_1')]);
  });

  it('downloads the members of a universe on a day (REQ-UNIV-SET-21)', async () => {
    const fixture = render('universe-members');
    fixture.componentRef.setInput('universeId', 'sp500');
    fixture.componentRef.setInput('asOf', '2025-06-30');
    fixture.detectChanges();
    fixture.nativeElement.querySelector('button').click();
    const req = await nextRequest(http, '/api/exports/universe-members');
    expect(req.request.urlWithParams).toContain('universe_id=sp500');
    expect(req.request.urlWithParams).toContain('as_of=2025-06-30');
    req.flush(new Blob(['as_of,ticker\r\n'], { type: 'text/csv' }));
    await tick(5);
    expect(clicked).toEqual([csvName('universe-members', 'sp500')]);
  });

  it('names and announces a file the row cap cut (REQ-BOOKS-X-14)', async () => {
    const info = vi.spyOn(TestBed.inject(ToastService), 'info');
    const fixture = render('orders');
    fixture.nativeElement.querySelector('button').click();
    const name = 'stonks-orders-pf_1-2026-12-12-cut-2024-01-02-to-2026-12-11.csv';
    (await nextRequest(http, '/api/exports/orders')).flush(new Blob(['client_id\r\n']), {
      headers: {
        'Content-Disposition': `attachment; filename="${name}"`,
        'X-Export-Cut': '100000',
        'X-Export-Range': '2024-01-02/2026-12-11',
      },
    });
    await tick(5);
    expect(clicked).toEqual([name]);
    expect(info).toHaveBeenCalledTimes(1);
    const [message] = info.mock.calls[0];
    expect(message).toContain('newest 100,000 rows');
    expect(message).toContain('2024-01-02 to 2026-12-11');
  });

  it('asks for one lab run by id', async () => {
    const fixture = render('lab-trials', 'lab_1');
    fixture.nativeElement.querySelector('button').click();
    const req = await nextRequest(http, '/api/exports/lab-trials');
    expect(req.request.urlWithParams).toContain('run_id=lab_1');
    req.flush(new Blob(['run_id\r\n']));
    await tick(5);
    expect(clicked[0]).toMatch(/^stonks-lab-trials-lab_1-\d{4}-\d{2}-\d{2}\.csv$/);
  });

  it("toasts the API's reason when the file cannot be made", async () => {
    const error = vi.spyOn(TestBed.inject(ToastService), 'error');
    const fixture = render('orders');
    fixture.nativeElement.querySelector('button').click();
    const body = new Blob(
      [JSON.stringify({ status: 404, title: 'Not Found', detail: 'you have no portfolio yet' })],
      {
        type: 'application/problem+json',
      },
    );
    (await nextRequest(http, '/api/exports/orders')).flush(body, {
      status: 404,
      statusText: 'Not Found',
    });
    await tick(5);
    expect(error).toHaveBeenCalledWith(
      'You have no portfolio yet. Reload the page to see what is there now.',
      'Download failed',
    );
    expect(clicked).toEqual([]);
  });

  it('names files like the server does', () => {
    expect(csvName('pnl', 'pf "x"', new Date('2026-09-27T10:00:00Z'))).toBe(
      'stonks-pnl-pf--x--2026-09-27.csv',
    );
    const doc = document;
    saveFile(doc, { blob: new Blob(['a']), filename: 'x.csv' });
    expect(clicked).toEqual(['x.csv']);
  });

  it('keeps the focus while the file is made and asks for it once (WCAG 2.4.3)', async () => {
    const fixture = render('orders');
    document.body.appendChild(fixture.nativeElement);
    const button: HTMLButtonElement = fixture.nativeElement.querySelector('button');
    button.focus();
    button.click();
    fixture.detectChanges();
    expect(button.getAttribute('aria-busy')).toBe('true');
    button.click();
    expect(document.activeElement).toBe(button);
    (await nextRequest(http, '/api/exports/orders')).flush(new Blob(['client_id\r\n']));
    await tick(5);
    fixture.detectChanges();
    expect(button.hasAttribute('aria-disabled')).toBe(false);
    expect(document.activeElement).toBe(button);
  });
});
