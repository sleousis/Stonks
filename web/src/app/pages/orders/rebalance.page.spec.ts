import { computed, signal } from '@angular/core';
import { FormFocusService } from '../../core/forms/form-focus.service';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ExecutionService } from '../../api/execution.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { book } from '../../../testing/portfolio-fixtures';
import {
  RebalancePage,
  algoText,
  rowsToTargets,
  skipText,
  targetsFromAddress,
  totalLine,
  tradeText,
} from './rebalance.page';

describe('rebalance helpers', () => {
  it('reads the target rows as fractions (F71)', () => {
    expect(
      rowsToTargets([
        { ticker: 'aapl.us', weight: '30' },
        { ticker: '', weight: '' },
        { ticker: 'MSFT.US', weight: '20' },
      ]),
    ).toEqual([
      { ticker: 'AAPL.US', weight: 0.3 },
      { ticker: 'MSFT.US', weight: 0.2 },
    ]);
  });

  it('names a row it cannot read', () => {
    expect(rowsToTargets([{ ticker: 'AAPL.US', weight: '' }])).toBe(
      'Give AAPL.US a weight from 0 to 100%.',
    );
    expect(rowsToTargets([{ ticker: '', weight: '10' }])).toBe('Pick a ticker for every weight.');
    expect(
      rowsToTargets([
        { ticker: 'A.US', weight: '10' },
        { ticker: 'a.us', weight: '5' },
      ]),
    ).toBe('A.US is listed twice.');
    expect(
      rowsToTargets([
        { ticker: 'A.US', weight: '70' },
        { ticker: 'B.US', weight: '40' },
      ]),
    ).toBe('The weights add up to more than 100%.');
    expect(rowsToTargets([])).toBe('Add at least one ticker and its weight.');
  });

  it('keeps a running total with the cash left', () => {
    expect(totalLine([{ weight: '30' }, { weight: '50' }])).toBe(
      'Targets add up to 80%. 20% stays in cash.',
    );
    expect(totalLine([{ weight: '70' }, { weight: '40' }])).toBe(
      'Targets add up to 110%, more than 100%.',
    );
  });

  it('opens with the targets a plan suggests (REQ-LEAD-BUY-6)', () => {
    expect(targetsFromAddress('vwce.xetra:80,EUNA.XETRA:19.5')).toEqual([
      { ticker: 'VWCE.XETRA', weight: '80' },
      { ticker: 'EUNA.XETRA', weight: '19.5' },
    ]);
    expect(targetsFromAddress('junk,A.US:nope,:5')).toEqual([]);
    expect(targetsFromAddress(undefined)).toEqual([]);
  });

  it('says why a line has no trade', () => {
    expect(skipText('below_one_share')).toBe('Less than one share');
    expect(skipText(null)).toBe('');
  });

  it('writes a trade as a capitalised side and a quantity', () => {
    expect(tradeText({ side: 'buy', quantity: 5, skipped: null })).toBe('Buy 5');
    expect(tradeText({ side: 'sell', quantity: 2.5, skipped: null })).toBe('Sell 2.5');
    expect(tradeText({ side: null, quantity: 0, skipped: 'no_cash' })).toBe('Not enough cash');
  });

  it('describes the algo setting in plain words', () => {
    expect(algoText(null)).toBe('Plain limit orders');
    expect(algoText({ algo: 'adaptive', params: { priority: 'patient' } })).toBe(
      'Adaptive, patient',
    );
    expect(algoText({ algo: 'vwap', params: { start_minutes: 0, end_minutes: 90 } })).toBe(
      'VWAP, 0 to 90 min after the open',
    );
  });
});

describe('RebalancePage', () => {
  function setup(items: unknown[] = [], parents: unknown[] = [], list = 'ready') {
    const state = signal(list);
    const load = vi.fn(async () => undefined);
    const current = signal<ReturnType<typeof book> | null>(
      list === 'ready' ? book({ id: 'pf_1', name: 'Main' }) : null,
    );
    const api = {
      settings: vi.fn(async () => ({ items })),
      setAlgo: vi.fn(async () => ({})),
      clearAlgo: vi.fn(async () => undefined),
      parents: vi.fn(async () => ({ items: parents })),
      plan: vi.fn(async () => ({
        portfolio_id: 'pf_1',
        turnover: 0.5,
        total_cost: 1,
        lines: [{ ticker: 'AAPL.US', side: 'buy', quantity: 1 }],
      })),
      confirm: vi.fn(async () => ({ written: 1 })),
    };
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ExecutionService, useValue: api },
        {
          provide: PortfolioContextService,
          useValue: {
            current,
            live: computed(() => false),
            query: () => ({}),
            state,
            askedBefore: () => list === 'failed',
            noBook: () => state() === 'ready' && !current(),
            error: () => new Error('down'),
            load,
          },
        },
      ],
    });
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    const fixture = TestBed.createComponent(RebalancePage);
    const page = fixture.componentInstance as unknown as {
      rows: { set(rows: { id: number; ticker: string; weight: string }[]): void };
      preview(): Promise<void>;
      write(): Promise<void>;
      plan: () => unknown;
      saveAlgo(): Promise<void>;
    };
    return { page, api, current, fixture, state, load };
  }

  it('shows a parent a halt stopped, with what it did not fill (REQ-EXEC-ALGO-10)', async () => {
    const stopped = {
      client_id: 'p1',
      portfolio_id: 'pf_1',
      ticker: 'AAPL.US',
      side: 'buy',
      quantity: 10,
      filled: 3,
      unfilled: 7,
      algo: 'twap',
      state: 'cancelled',
      state_reason: 'stopped by halt: kill (portfolio pf_1)',
      window_start: '2026-03-18T13:30:00Z',
      window_end: '2026-03-18T14:30:00Z',
      slices: [],
    };
    const { fixture } = setup([], [stopped, { ...stopped, client_id: 'p2', state_reason: null }]);
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    const items = [...fixture.nativeElement.querySelectorAll('.parents li')].map(
      (li: HTMLElement) => li.textContent?.replace(/\s+/g, ' ') ?? '',
    );
    expect(items).toHaveLength(2);
    expect(items[0]).toContain('stopped by halt');
    expect(items[0]).toContain('7 not filled');
    expect(items[1]).not.toContain('stopped by halt');
  });

  it('goes to the row the plan stops at (REQ-UX-PAGE-11)', async () => {
    const { page } = setup();
    const fail = vi.spyOn(TestBed.inject(FormFocusService), 'fail').mockReturnValue();
    const aapl = { id: 0, ticker: 'AAPL.US', weight: '50' };
    const cases: [{ id: number; ticker: string; weight: string }[], string][] = [
      [[aapl, { id: 1, ticker: 'MSFT.US', weight: '' }], 'rb-weight-1'],
      [[aapl, { id: 1, ticker: '', weight: '10' }], 'rb-ticker-1-input'],
      [[aapl, { ...aapl, id: 1 }], 'rb-ticker-1-input'],
      [[aapl, { id: 1, ticker: 'MSFT.US', weight: '60' }], 'rb-weight-1'],
      [[{ id: 0, ticker: '', weight: '' }], 'rb-ticker-0-input'],
    ];
    for (const [rows, id] of cases) {
      page.rows.set(rows);
      await page.preview();
      expect(fail).toHaveBeenLastCalledWith(id, 'rb-problem');
    }
  });

  it('reads the reason on the field the plan stops at (WCAG 3.3.1)', async () => {
    const { page, fixture } = setup();
    document.body.append(fixture.nativeElement);
    fixture.detectChanges();
    page.rows.set([{ id: 0, ticker: '', weight: '50' }]);
    await page.preview();
    await fixture.whenStable();
    const field = document.getElementById('rb-ticker-0-input')!;
    expect(document.activeElement).toBe(field);
    expect(field.getAttribute('aria-describedby')?.split(' ')).toContain('rb-problem');
    expect(document.getElementById('rb-problem')?.textContent).toContain('Pick a ticker');
    fixture.nativeElement.remove();
  });

  it('says the portfolios could not be read instead of loading for ever (WCAG 4.1.3)', async () => {
    const { fixture, state, current, load } = setup([], [], 'failed');
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('[role="alert"]')?.textContent).toContain(
      'Could not load your portfolios',
    );
    expect(el.querySelector('app-loading-state')).toBeNull();
    el.querySelector<HTMLButtonElement>('app-error-state button')!.click();
    expect(load).toHaveBeenCalledWith(true);
    // No portfolio at all: the way to open one.
    state.set('ready');
    fixture.detectChanges();
    expect(el.textContent).toContain('No portfolio yet');
    current.set(book({ id: 'pf_1', name: 'Main' }));
    fixture.detectChanges();
    expect(el.querySelector('#plan-title')).not.toBeNull();
  });

  it('keeps the focus after a row is removed (WCAG 2.4.3)', async () => {
    const { page, fixture } = setup();
    document.body.append(fixture.nativeElement);
    page.rows.set([
      { id: 0, ticker: 'AAPL.US', weight: '50' },
      { id: 1, ticker: 'MSFT.US', weight: '50' },
    ]);
    fixture.detectChanges();
    const last = [...fixture.nativeElement.querySelectorAll('.remove')].at(-1) as HTMLElement;
    last.focus();
    last.click();
    await fixture.whenStable();
    expect(document.activeElement?.id).toBe('rb-add');
    fixture.nativeElement.remove();
  });

  it('never writes tickets for targets other than the previewed plan', async () => {
    const { page, api } = setup();
    page.rows.set([{ id: 0, ticker: 'AAPL.US', weight: '50' }]);
    await page.preview();
    expect(page.plan()).not.toBeNull();
    page.rows.set([{ id: 0, ticker: 'MSFT.US', weight: '100' }]);
    await page.write();
    expect(api.confirm).not.toHaveBeenCalled();
    expect(page.plan()).toBeNull();
  });

  it('never writes tickets for another portfolio than the previewed one', async () => {
    const { page, api, current } = setup();
    page.rows.set([{ id: 0, ticker: 'AAPL.US', weight: '50' }]);
    await page.preview();
    current.set(book({ id: 'pf_2', name: 'Other', trading: 'live' }));
    await page.write();
    expect(api.confirm).not.toHaveBeenCalled();
  });

  it('starts the algo form from the stored setting, so Save keeps it', async () => {
    const { page, api, fixture } = setup([
      {
        portfolio_id: 'pf_1',
        strategy_id: null,
        algo: 'twap',
        params: { end_minutes: 90 },
        updated_at: '2026-09-28T10:00:00Z',
        updated_by: null,
      },
    ]);
    fixture.detectChanges();
    await fixture.whenStable();
    await page.saveAlgo();
    expect(api.clearAlgo).not.toHaveBeenCalled();
    expect(api.setAlgo).toHaveBeenCalledWith('pf_1', {
      algo: 'twap',
      params: { end_minutes: 90 },
    });
  });

  it('writes the previewed plan', async () => {
    const { page, api } = setup();
    page.rows.set([{ id: 0, ticker: 'AAPL.US', weight: '50' }]);
    await page.preview();
    await page.write();
    expect(api.confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        portfolio_id: 'pf_1',
        targets: [{ ticker: 'AAPL.US', weight: 0.5 }],
      }),
    );
  });

  it('drops the plan on screen when another portfolio is picked (REQ-UX-SHELL-14)', async () => {
    const { page, current } = setup();
    page.rows.set([{ id: 1, ticker: 'AAPL.US', weight: '50' }]);
    await page.preview();
    expect(page.plan()).not.toBeNull();
    current.set(book({ id: 'pf_2', name: 'Other' }));
    expect(page.plan()).toBeNull();
  });
});
