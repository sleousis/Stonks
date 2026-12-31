import { computed, signal } from '@angular/core';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import type { TicketView } from '../../api/tickets.service';
import { SessionService } from '../../core/auth/session.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import type { HaltView } from '../../api/models';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { TicketCountService } from '../../core/tickets/ticket-count.service';
import { serverSaysMoved } from '../../../testing/console-events';
import { nextRequest, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { TicketActions } from '../tickets/ticket-actions';
import { HomeStore } from './home-store';
import { WaitingBlock, waitingLine } from './waiting-block';

function ticket(over: Partial<TicketView> = {}): TicketView {
  return {
    id: 'tk1',
    client_id: 'c1',
    portfolio_id: 'pf_paper',
    portfolio_name: 'Practice',
    as_of: '2026-09-25',
    created_at: '2026-09-25T21:00:00Z',
    expires_at: '2026-09-26T13:00:00Z',
    decided_at: null,
    decided_by: null,
    decision_reason: null,
    hold: 'approve_mode',
    limit_price: null,
    notional: 1250,
    order_type: 'market',
    position_effect: 'open',
    quantity: 10,
    reason: {},
    reference_price: 125,
    rules: [],
    side: 'buy',
    status: 'awaiting_approval',
    status_reason: null,
    strategy_id: 'momentum-v3',
    ticker: 'AAA.US',
    // The server stamps each order; the live fixture portfolio trades real money.
    live: over.portfolio_id === 'pf_live',
    ...over,
  } as TicketView;
}

const page = <T>(items: T[], total = items.length) => ({ items, total, limit: 50, offset: 0 });

describe('WaitingBlock', () => {
  let fixture: ComponentFixture<WaitingBlock>;
  let http: HttpTestingController;
  let checkStamps: ReturnType<typeof vi.fn>;
  let approve: ReturnType<typeof vi.fn>;
  let approveRun: ReturnType<typeof vi.fn>;
  let can: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    checkStamps = vi.fn();
    approve = vi.fn(async () => []);
    approveRun = vi.fn(async (run: { tickets: TicketView[] }) =>
      run.tickets.map((t) => ({ ...t, status: 'approved' })),
    );
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        HomeStore,
        {
          provide: TicketActions,
          useValue: { approve, approveRun, reject: vi.fn(async () => null) },
        },
        { provide: TicketCountService, useValue: { refresh: vi.fn(async () => undefined) } },
        {
          provide: PortfolioContextService,
          useValue: {
            options: signal([
              book({ id: 'pf_paper', name: 'Practice' }),
              book({ id: 'pf_live', name: 'Real', trading: 'live' }),
            ]),
            current: () => book({ id: 'pf_paper', name: 'Practice' }),
            selectedId: computed(() => 'pf_paper'),
            query: () => ({}),
            checkStamps,
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    can = vi.spyOn(TestBed.inject(SessionService), 'can').mockReturnValue(true);
  });

  afterEach(() => http.verify());

  async function render(tickets: TicketView[], suggested = 0): Promise<HTMLElement> {
    fixture = TestBed.createComponent(WaitingBlock);
    fixture.detectChanges();
    (await nextRequest(http, '/api/tickets')).flush(page(tickets));
    (await nextRequest(http, '/api/orders/drafts')).flush(page([], suggested));
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
    return fixture.nativeElement as HTMLElement;
  }

  it('checks PAPER or LIVE of what waits against the portfolio list', async () => {
    await render([ticket()]);
    expect(checkStamps).toHaveBeenCalledWith([expect.objectContaining({ id: ticket().id })]);
  });

  it('shows nothing while nothing waits', async () => {
    const el = await render([]);
    expect(el.querySelector('section')).toBeNull();
  });

  it('puts what waits at the top of Today, Approve and Reject one tap away (F1)', async () => {
    const el = await render(
      [ticket(), ticket({ id: 'tk2', portfolio_id: 'pf_live', portfolio_name: 'Real' })],
      1,
    );
    expect(el.querySelector('h2')?.textContent).toContain('Waiting for you');
    expect(el.querySelector('h2 .count-badge')?.textContent?.trim()).toBe('3');
    expect(el.querySelector('.line')?.textContent).toContain(
      '2 orders and 1 suggested order wait for you.',
    );
    expect(el.querySelector('.head a')?.getAttribute('href')).toBe('/orders/approvals');
    const [paper, live] = [...el.querySelectorAll('.ticket-row')];
    // Real money is brass: its amount and its Approve, with the LIVE stamp on its run.
    const liveRun = [...el.querySelectorAll('.run')][1];
    expect(liveRun.querySelector('.run-head app-mode-stamp')?.textContent).toContain('LIVE');
    expect(live.querySelector('.about')?.classList).toContain('brass');
    expect(live.querySelector('.btn-live')?.textContent).toContain('Approve');
    expect(paper.querySelector('.btn-live')).toBeNull();
    expect(paper.querySelector('.btn-primary')?.textContent).toContain('Approve Buy AAA.US');

    paper.querySelector<HTMLButtonElement>('.btn-primary')!.click();
    await tick();
    expect(approve).toHaveBeenCalledWith([expect.objectContaining({ id: 'tk1' })], 'Practice');
    // Read again after a decision.
    (await nextRequest(http, '/api/tickets')).flush(page([]));
    (await nextRequest(http, '/api/orders/drafts')).flush(page([], 0));
  });

  it('lists the first three and links to the rest', async () => {
    const el = await render(
      Array.from({ length: 5 }, (_, i) => ticket({ id: `t${i}`, ticker: `T${i}.US` })),
    );
    expect(el.querySelectorAll('.ticket-row')).toHaveLength(3);
    expect(el.querySelector('.more')?.textContent).toContain('See all 5 on Approvals');
  });

  it('offers Approve all for a run of several orders, through the run ticket (flow 2)', async () => {
    const run = [
      ticket(),
      ticket({ id: 'tk2', ticker: 'BBB.US' }),
      ticket({ id: 'tk3', ticker: 'CCC.US' }),
    ];
    const el = await render(run);
    const head = el.querySelector('.run-head')!;
    expect(head.textContent).toContain('Practice');
    expect(head.querySelector('app-mode-stamp')?.textContent).toContain('PAPER');
    const all = head.querySelector<HTMLButtonElement>('button')!;
    expect(all.textContent?.replace(/\s+/g, ' ').trim()).toBe('Approve all 3 orders in Practice');
    expect(all.classList).toContain('btn-primary');
    expect(all.classList).not.toContain('btn-live');
    // One primary per run: the rows' own Approve are plain beside Approve all.
    expect(el.querySelectorAll('.ticket-row .btn-primary')).toHaveLength(0);

    all.click();
    await tick();
    expect(approveRun).toHaveBeenCalledWith(
      expect.objectContaining({ portfolioName: 'Practice', live: false, tickets: run }),
    );
    // The run leaves the block at once, then the block reads again.
    fixture.detectChanges();
    expect(el.querySelector('section')).toBeNull();
    (await nextRequest(http, '/api/tickets')).flush(page([]));
    (await nextRequest(http, '/api/orders/drafts')).flush(page([], 0));
  });

  it('keeps brass and LIVE on the Approve all of a real-money run', async () => {
    const el = await render([
      ticket({ portfolio_id: 'pf_live', portfolio_name: 'Real' }),
      ticket({ id: 'tk2', portfolio_id: 'pf_live', portfolio_name: 'Real' }),
    ]);
    const head = el.querySelector('.run-head')!;
    expect(head.querySelector('app-mode-stamp')?.textContent).toContain('LIVE');
    expect(head.querySelector('button')?.classList).toContain('btn-live');
  });

  it('lists the head of every run, even once the rows are used up', async () => {
    const paper = [0, 1, 2].map((i) => ticket({ id: `p${i}`, ticker: `P${i}.US` }));
    const live = [0, 1].map((i) =>
      ticket({ id: `l${i}`, ticker: `L${i}.US`, portfolio_id: 'pf_live', portfolio_name: 'Real' }),
    );
    const el = await render([...paper, ...live]);
    expect(el.querySelectorAll('.ticket-row')).toHaveLength(3);
    const heads = [...el.querySelectorAll('.run-head')];
    expect(heads).toHaveLength(2);
    expect(heads[1].querySelector('button')?.classList).toContain('btn-live');
    expect(el.querySelector('.more')?.textContent).toContain('See all 5 on Approvals');
  });

  it('gives a run of one order only its own Approve', async () => {
    const el = await render([ticket()]);
    expect(el.querySelector('.run-head button')).toBeNull();
    expect(el.querySelector('.ticket-row .btn-primary')?.textContent).toContain('Approve');
  });

  it('shows a viewer what waits with no Approve or Reject (flow 1)', async () => {
    can.mockReturnValue(false);
    const el = await render([ticket(), ticket({ id: 'tk2' })]);
    expect(el.querySelector('section')).not.toBeNull();
    expect(el.querySelectorAll('button')).toHaveLength(0);
  });

  it('says once that approving still works while trading is stopped (REQ-UX-STATE-4)', async () => {
    TestBed.inject(HaltStateService).add({
      id: 1,
      kind: 'kill',
      scope: 'global',
      portfolio_id: null,
      user_id: null,
      halt: 'all',
      active: true,
      reason: 'Odd fills.',
      tripped_by: 'system',
      tripped_at: '2026-12-11T15:39:00Z',
    } as HaltView);
    const el = await render([
      ticket({ id: 'tk_1', portfolio_id: 'pf_paper' }),
      ticket({ id: 'tk_2', portfolio_id: 'pf_live' }),
    ]);
    const runs = [...el.querySelectorAll('.run')];
    const of = (name: string) => runs.find((r) => r.textContent?.includes(name))!;
    // The top of Today already says why for the picked portfolio.
    expect(of('Practice').querySelector('.callout')).toBeNull();
    expect(of('Practice').textContent).toContain('You can still approve.');
    expect(of('Real').querySelector('.callout')?.textContent).toContain('Reason: Odd fills.');
  });

  it('words the count', () => {
    expect(waitingLine(1, 0)).toBe('1 order waits for you.');
    expect(waitingLine(0, 2)).toBe('2 suggested orders wait for you.');
  });

  it('an order decided elsewhere leaves Today within seconds (REQ-QUAL-LIFT-5)', async () => {
    const el = await render([ticket(), ticket({ id: 'tk2', ticker: 'BBB.US' })]);
    expect(el.querySelector('h2 .count-badge')?.textContent?.trim()).toBe('2');
    serverSaysMoved('tickets');
    fixture.detectChanges();
    (await nextRequest(http, '/api/tickets')).flush(page([ticket()]));
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('h2 .count-badge')?.textContent?.trim()).toBe('1');
    expect(el.textContent).not.toContain('BBB.US');
  });
});
