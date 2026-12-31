import { TestBed } from '@angular/core/testing';

import type { PortfolioRef } from '../../api/portfolios.service';
import { type TicketView, TicketsService } from '../../api/tickets.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { book } from '../../../testing/portfolio-fixtures';
import { APPROVED_AS_SUGGESTED, TicketActions, runAmount, ticketRuns } from './ticket-actions';

function ticket(over: Partial<TicketView> = {}): TicketView {
  return {
    id: 'tk1',
    portfolio_id: 'pf_paper',
    portfolio_name: 'Practice',
    as_of: '2026-12-04',
    sends_to: 'broker_paper',
    submit_after: '2026-12-07T13:40:00Z',
    expires_at: '2026-12-07T14:00:00Z',
    side: 'buy',
    ticker: 'AAA.US',
    quantity: 5,
    notional: 100,
    currency: 'USD',
    status: 'awaiting_approval',
    live: false,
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
        ticket({
          id: 'tk2',
          portfolio_id: 'pf_live',
          portfolio_name: 'Real',
          notional: 50,
          live: true,
        }),
        ticket({ id: 'tk3', notional: 25 }),
      ],
      BOOKS,
    );
    expect(runs.map((r) => [r.portfolioName, r.tickets.map((t) => t.id)])).toEqual([
      ['Practice', ['tk1', 'tk3']],
      ['Real', ['tk2']],
    ]);
    expect(runs[0]).toMatchObject({ live: false });
    expect(runs[1]).toMatchObject({ live: true, stage: 'live_small' });
  });

  it('shows orders in different currencies apart, never added up (REQ-UX-MONEY-10)', () => {
    const tickets = [
      ticket(),
      ticket({ id: 'tk2', notional: 50, currency: 'EUR' }),
      ticket({ id: 'tk3', notional: 25 }),
    ];
    expect(runAmount({ tickets })).toBe('$125.00 + €50.00');
    expect(runAmount({ tickets: [ticket({ currency: null })] })).toBe('100.00');
  });

  it('takes paper or real money from the ticket, not from a list read before a stage change', () => {
    const [promoted] = ticketRuns([ticket({ live: true })], BOOKS);
    expect(promoted.live).toBe(true);
    const [demoted] = ticketRuns([ticket({ portfolio_id: 'pf_live', live: false })], BOOKS);
    expect(demoted.live).toBe(false);
  });

  it('is real money as soon as one ticket of the run is', () => {
    const [run] = ticketRuns([ticket(), ticket({ id: 'tk2', live: true })], BOOKS);
    expect(run.live).toBe(true);
  });
});

describe('TicketActions.approveRun', () => {
  let confirm: ReturnType<typeof vi.fn>;
  let ensure: ReturnType<typeof vi.fn>;
  let approve: ReturnType<typeof vi.fn>;
  let toast: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    confirm = vi.fn(async () => true);
    ensure = vi.fn(async () => true);
    toast = vi.fn();
    approve = vi.fn(async (ids: string[]) => ({
      items: ids.map((id) => ticket({ id, status: 'approved' })),
    }));
    TestBed.configureTestingModule({
      providers: [
        { provide: ConfirmService, useValue: { confirm } },
        { provide: StepUpService, useValue: { ensure } },
        { provide: TicketsService, useValue: { approve } },
        { provide: ToastService, useValue: { success: toast } },
      ],
    });
  });

  const run = () => ticketRuns([ticket(), ticket({ id: 'tk2' }), ticket({ id: 'tk3' })], BOOKS)[0];

  it('sums the costs and gives the exchange time of the send-by (REQ-UX-MONEY-8, DS-7)', async () => {
    const costs = { spread_and_impact: 0.5, fees: 1, total: 1.5, model: 'cost_model' as const };
    const zoned = ticketRuns(
      [
        ticket({ estimated_costs: costs, exchange_time_zone: 'America/New_York' }),
        ticket({ id: 'tk2', estimated_costs: costs, exchange_time_zone: 'America/New_York' }),
      ],
      BOOKS,
    )[0];
    await TestBed.inject(TicketActions).approveRun(zoned);
    const lines = confirm.mock.calls[0][0].ticket.lines as {
      label: string;
      value: string;
    }[];
    expect(lines.find((l) => l.label === 'Costs and fees')?.value).toMatch(/^about .*3\.00$/);
    expect(lines.find((l) => l.label === 'Send by')?.value).toContain(
      '(Exchange time: 09:00 New York)',
    );
  });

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
      'Costs and fees',
      'Send by',
    ]);
    expect(options.ticket.lines[1].value).toBe('3');
    expect(ensure).toHaveBeenCalledTimes(1);
    expect(approve).toHaveBeenCalledWith(['tk1', 'tk2', 'tk3'], APPROVED_AS_SUGGESTED);
    expect(Array.isArray(done) && done.map((t) => t.status)).toEqual([
      'approved',
      'approved',
      'approved',
    ]);
  });

  it('keeps LIVE on the ticket of a real-money run', async () => {
    const live = ticketRuns(
      [
        ticket({ portfolio_id: 'pf_live', portfolio_name: 'Real', live: true }),
        ticket({ id: 'tk2', portfolio_id: 'pf_live', portfolio_name: 'Real', live: true }),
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

  it('says where the orders go: broker, paper account or nowhere (REQ-EXEC-TKT-20)', async () => {
    const words = async (sends_to: TicketView['sends_to']) => {
      const tickets = [ticket({ sends_to }), ticket({ id: 'tk2', sends_to })];
      await TestBed.inject(TicketActions).approveRun(ticketRuns(tickets, BOOKS)[0]);
      return [confirm.mock.lastCall![0].message as string, toast.mock.lastCall![0] as string];
    };
    for (const said of await words('broker_paper'))
      expect(said).toContain("broker's paper account");
    for (const said of await words('broker')) expect(said).toContain('to your broker ');
    for (const said of await words('none')) {
      expect(said).toContain('no broker connected, so nothing is sent');
    }
  });
});
