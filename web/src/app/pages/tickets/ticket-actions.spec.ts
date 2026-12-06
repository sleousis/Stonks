import { TestBed } from '@angular/core/testing';

import type { PortfolioRef } from '../../api/portfolios.service';
import { type TicketView, TicketsService } from '../../api/tickets.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { book } from '../../../testing/portfolio-fixtures';
import { TicketActions, ticketRuns } from './ticket-actions';

function ticket(over: Partial<TicketView> = {}): TicketView {
  return {
    id: 'tk1',
    portfolio_id: 'pf_paper',
    portfolio_name: 'Practice',
    as_of: '2026-12-04',
    expires_at: '2026-12-07T14:00:00Z',
    side: 'buy',
    ticker: 'AAA.US',
    quantity: 5,
    notional: 100,
    status: 'awaiting_approval',
    ...over,
  } as TicketView;
}

const BOOKS: PortfolioRef[] = [
  book({ id: 'pf_paper', name: 'Practice' }),
  book({ id: 'pf_live', name: 'Real', trading: 'live', live_stage: 'live_small' }),
];

describe('ticketRuns', () => {
  it('groups tickets by portfolio and trading run, in the order they came', () => {
    const runs = ticketRuns(
      [
        ticket(),
        ticket({ id: 'tk2', portfolio_id: 'pf_live', portfolio_name: 'Real', notional: 50 }),
        ticket({ id: 'tk3', notional: 25 }),
      ],
      BOOKS,
    );
    expect(runs.map((r) => [r.portfolioName, r.tickets.map((t) => t.id)])).toEqual([
      ['Practice', ['tk1', 'tk3']],
      ['Real', ['tk2']],
    ]);
    expect(runs[0]).toMatchObject({ live: false, notional: 125 });
    expect(runs[1]).toMatchObject({ live: true, stage: 'live_small', notional: 50 });
  });

  it('treats a run of an unknown portfolio as real money, the safe way round', () => {
    const [run] = ticketRuns([ticket({ portfolio_id: 'pf_gone' })], BOOKS);
    expect(run.live).toBe(true);
  });
});

describe('TicketActions.approveRun', () => {
  let confirm: ReturnType<typeof vi.fn>;
  let ensure: ReturnType<typeof vi.fn>;
  let approve: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    confirm = vi.fn(async () => true);
    ensure = vi.fn(async () => true);
    approve = vi.fn(async (ids: string[]) => ({
      items: ids.map((id) => ticket({ id, status: 'approved' })),
    }));
    TestBed.configureTestingModule({
      providers: [
        { provide: ConfirmService, useValue: { confirm } },
        { provide: StepUpService, useValue: { ensure } },
        { provide: TicketsService, useValue: { approve } },
        { provide: ToastService, useValue: { success: vi.fn() } },
      ],
    });
  });

  const run = () => ticketRuns([ticket(), ticket({ id: 'tk2' }), ticket({ id: 'tk3' })], BOOKS)[0];

  it('shows the run ticket, then asks for the code, then approves every order in one call', async () => {
    const done = await TestBed.inject(TicketActions).approveRun(run());
    const options = confirm.mock.calls[0][0];
    expect(options.title).toBe('Approve 3 orders in Practice?');
    expect(options.confirmLabel).toBe('Approve 3');
    expect(options.ticket.kind).toBe('Approve a trading run');
    expect(options.ticket.live).toBe(false);
    expect(options.ticket.lines.map((l: { label: string }) => l.label)).toEqual([
      'Portfolio',
      'Orders',
      'About',
      'Send by',
    ]);
    expect(options.ticket.lines[1].value).toBe('3');
    expect(ensure).toHaveBeenCalledTimes(1);
    expect(approve).toHaveBeenCalledWith(['tk1', 'tk2', 'tk3']);
    expect(Array.isArray(done) && done.map((t) => t.status)).toEqual([
      'approved',
      'approved',
      'approved',
    ]);
  });

  it('keeps LIVE on the ticket of a real-money run', async () => {
    const live = ticketRuns(
      [
        ticket({ portfolio_id: 'pf_live', portfolio_name: 'Real' }),
        ticket({ id: 'tk2', portfolio_id: 'pf_live', portfolio_name: 'Real' }),
      ],
      BOOKS,
    )[0];
    await TestBed.inject(TicketActions).approveRun(live);
    expect(confirm.mock.calls[0][0].ticket.live).toBe(true);
    expect(confirm.mock.calls[0][0].ticket.orders).toBe(true);
  });

  it('sends nothing and asks for no code when the ticket is closed', async () => {
    confirm.mockResolvedValue(false);
    expect(await TestBed.inject(TicketActions).approveRun(run())).toBe('declined');
    expect(ensure).not.toHaveBeenCalled();
    expect(approve).not.toHaveBeenCalled();
  });
});
