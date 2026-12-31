import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { FilingReviewView, ReviewFigure } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, tick } from '../../../testing/http';
import { fullAmount, readAmount } from './filing-amount';
import { FilingReviewPage } from './filing-review.page';

const figure = (id: number, extra: Partial<ReviewFigure> = {}): ReviewFigure => ({
  id,
  line_item: 'net_income',
  unit: 'USD',
  period_start: '2023-01-01',
  period_end: '2023-12-31',
  document_value: null,
  stored_value: null,
  later_value: null,
  matches: null,
  readings: 0,
  ...extra,
});

const READ = { document_value: 5e6, stored_value: 5e6, matches: true, readings: 1 };

const review = (extra: Partial<FilingReviewView> = {}): FilingReviewView => ({
  id: 1,
  created_at: '2026-12-29T08:00:00Z',
  required: 150,
  allowed_misses: 2,
  figures: 4,
  checked: 1,
  matched: 1,
  read_again: 0,
  complete: false,
  passed: false,
  vendor: { compared: 400, differ: 12, companies: 40, share: 0.03, small: false },
  filings: [
    {
      ticker: 'AAA.US',
      form: '10-K',
      accession_number: '0000000001-24-000001',
      filing_date: '2024-02-01',
      document_url: 'https://www.sec.gov/a',
      figures: [figure(1, READ)],
    },
    {
      ticker: 'BBB.US',
      form: '10-Q',
      accession_number: '0000000002-24-000001',
      filing_date: '2024-05-01',
      document_url: 'https://www.sec.gov/b',
      figures: [figure(2), figure(3, { line_item: 'eps_diluted', unit: 'USD/shares' })],
    },
  ],
  ...extra,
});

describe('amounts as a filing prints them', () => {
  it('reads commas, dollars and brackets, and refuses anything else', () => {
    expect(readAmount('1,234.5')).toBe(1234.5);
    expect(readAmount('$ (56)')).toBe(-56);
    expect(readAmount('-7')).toBe(-7);
    expect(readAmount('.42')).toBe(0.42);
    for (const wrong of ['', '1,23', '1.234,5', '12 million', '(5', '1e6']) {
      expect(readAmount(wrong)).toBeNull();
    }
  });

  it('scales amounts and never a figure per share', () => {
    expect(fullAmount(5, figure(1), 1_000_000)).toBe(5_000_000);
    expect(fullAmount(1.25, figure(1, { unit: 'USD/shares' }), 1_000_000)).toBe(1.25);
  });
});

describe('FilingReviewPage', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<FilingReviewPage>;
  const confirm = { confirm: vi.fn() };
  const text = () => (fixture.nativeElement as HTMLElement).textContent!.replace(/\s+/g, ' ');
  const el = <T extends HTMLElement>(css: string) =>
    (fixture.nativeElement as HTMLElement).querySelector<T>(css)!;
  const button = (label: string) =>
    [...(fixture.nativeElement as HTMLElement).querySelectorAll('button')].find((b) =>
      b.textContent!.includes(label),
    )!;
  const settle = async () => {
    await tick();
    fixture.detectChanges();
  };

  beforeEach(() => {
    confirm.confirm.mockReset();
    TestBed.configureTestingModule({
      imports: [FilingReviewPage],
      providers: [
        provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: ConfirmService, useValue: confirm },
        {
          provide: SessionService,
          useValue: { can: () => true, user: () => null, csrfToken: () => 'x' },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  async function open(body: FilingReviewView | null): Promise<void> {
    fixture = TestBed.createComponent(FilingReviewPage);
    fixture.detectChanges();
    (await nextRequest(http, '/api/filing-review')).flush(body);
    await settle();
  }

  it('opens on the first filing with a figure to read and never shows the stored one', async () => {
    await open(review());
    expect(text()).toContain('1 of 150 figures read, 1 match');
    expect(text()).toContain('At least 148 of 150 must match.');
    expect(el('#filing-title').textContent).toContain('BBB.US');
    expect(text()).not.toContain('Stored');
  });

  it('sends the full amount, stays on the filing and then shows both', async () => {
    await open(review());
    const input = el<HTMLInputElement>('#fr-2');
    input.value = '(5)';
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    el('form').dispatchEvent(new Event('submit', { cancelable: true }));
    const put = await nextRequest(http, '/api/filing-review/figures/2', 'PUT');
    expect(put.request.method).toBe('PUT');
    expect(put.request.body).toEqual({ reading: -5_000_000 });
    const after = review({ checked: 2 });
    after.filings[1].figures[0] = figure(2, {
      document_value: -5e6,
      stored_value: -4e6,
      matches: false,
      readings: 1,
    });
    put.flush(after);
    await settle();
    expect(el('#filing-title').textContent).toContain('BBB.US');
    expect(el('#fr-out-2').textContent).toContain('It differs.');
    expect(el('#fr-out-2').textContent).toContain('4,000,000');
  });

  it('sends nothing while one figure cannot be read', async () => {
    await open(review());
    for (const [id, value] of [
      ['#fr-2', '5'],
      ['#fr-3', 'about 1'],
    ]) {
      const input = el<HTMLInputElement>(id);
      input.value = value;
      input.dispatchEvent(new Event('input'));
    }
    fixture.detectChanges();
    el('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await settle();
    expect(el('#fr-3').getAttribute('aria-invalid')).toBe('true');
    http.expectNone('/api/filing-review/figures/2');
  });

  it('asks before a new draw gives up readings', async () => {
    confirm.confirm.mockResolvedValue(false);
    await open(review());
    button('Draw new filings').click();
    await settle();
    expect(confirm.confirm).toHaveBeenCalledOnce();
    http.expectNone((r) => r.method === 'POST');
  });

  it('offers the first draw when there is none', async () => {
    await open(null);
    button('Draw 30 filings').click();
    const post = await nextRequest(http, '/api/filing-review', 'POST');
    expect(post.request.method).toBe('POST');
    expect(post.request.body).toEqual({ replace: false });
    post.flush(review());
    await settle();
    expect(text()).toContain('BBB.US');
  });
});
