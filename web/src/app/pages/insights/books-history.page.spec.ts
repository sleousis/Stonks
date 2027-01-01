import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { BooksEntryView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { MONEY_MASK, moneyHidden } from '../../core/format/format';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { BooksHistoryPage, actionText, changeText, changesText } from './books-history.page';

const ENTRIES: BooksEntryView[] = [
  {
    id: 2,
    at: '2026-09-25T10:00:00Z',
    actor_name: 'Alice',
    action: 'tax_settings.update',
    target_id: 'pf_1',
    changes: [{ field: 'lot_method', old: 'fifo', new: 'specific' }],
  },
  {
    id: 1,
    at: '2026-09-24T10:00:00Z',
    actor_name: 'Alice',
    action: 'cash_flow.deposit',
    target_id: 'pf_1',
    changes: [{ field: 'amount', old: null, new: '500' }],
  },
];

describe('BooksHistoryPage (REQ-BOOKS-AUD-1)', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    const current = signal(book({ id: 'pf_1', name: 'Main', is_default: true }));
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: PortfolioContextService,
          useValue: {
            selectedId: () => 'pf_1',
            current,
            live: () => false,
            state: () => 'ready',
            noBook: () => false,
            query: () => ({ portfolio_id: 'pf_1' }),
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  async function render(entries: BooksEntryView[]): Promise<HTMLElement> {
    const fixture = TestBed.createComponent(BooksHistoryPage);
    fixture.detectChanges();
    (await nextRequest(http, '/api/portfolios/pf_1/books-history')).flush(page(entries));
    await tick(2);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('lists each change with who, when and the values before and after', async () => {
    const el = await render(ENTRIES);
    const rows = [...el.querySelectorAll('tbody tr')].map((r) => r.textContent ?? '');
    expect(rows[0]).toContain('Tax settings changed');
    expect(rows[0]).toContain('Lot method: Oldest first (FIFO), now Specific lots');
    expect(rows[0]).toContain('Alice');
    expect(rows[1]).toContain('Deposit recorded');
    expect(rows[1]).toContain('Amount: 500');
  });

  it('masks an amount while money is hidden (REQ-BOOKS-X-10)', () => {
    moneyHidden.set(true);
    try {
      expect(changeText({ field: 'amount', old: null, new: '500' })).toBe(`Amount: ${MONEY_MASK}`);
      expect(changeText({ field: 'picks', old: null, new: '3' })).toBe('Lots: 3');
    } finally {
      moneyHidden.set(false);
    }
  });

  // REQ-BOOKS-AUD-4
  it('never shows a row number or a stored key', () => {
    const text = changesText([
      { field: 'id', old: null, new: '4' },
      { field: 'amount', old: null, new: '-5000.0' },
      { field: 'flow_date', old: null, new: '2026-09-24' },
      {
        field: 'reverses',
        old: null,
        new: 'id 3, kind deposit, amount 5000.0, flow_date 2026-09-24',
      },
    ]);
    expect(text).not.toContain('Entry');
    expect(text).not.toMatch(/\bid\b|flow_date|kind/);
    expect(text).toContain('Takes back: the deposit of 5,000');
    expect(changeText({ field: 'picks', old: null, new: 'buy_fill_id 3, quantity 5.0' })).toBe(
      'Lots: 5 from buy 3',
    );
  });

  it('says what will show before the first change', async () => {
    const el = await render([]);
    expect(el.textContent).toContain('No changes yet');
  });

  it('puts an unknown action and a removed value in words', () => {
    expect(actionText('cash_flow.other')).not.toBe('');
    expect(changeText({ field: 'picks', old: 'lot 3', new: null })).toBe('Lots: lot 3, now none');
  });
});
