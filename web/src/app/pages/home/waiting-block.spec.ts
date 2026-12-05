import { computed, signal } from '@angular/core';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import type { TicketView } from '../../api/tickets.service';
import { SessionService } from '../../core/auth/session.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { TicketCountService } from '../../core/tickets/ticket-count.service';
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
    ...over,
  } as TicketView;
}

const page = <T>(items: T[], total = items.length) => ({ items, total, limit: 50, offset: 0 });

describe('WaitingBlock', () => {
  let fixture: ComponentFixture<WaitingBlock>;
  let http: HttpTestingController;
  let approve: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    approve = vi.fn(async () => []);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        HomeStore,
        { provide: TicketActions, useValue: { approve, reject: vi.fn(async () => null) } },
        { provide: TicketCountService, useValue: { refresh: vi.fn(async () => undefined) } },
        {
          provide: PortfolioContextService,
          useValue: {
            options: signal([
              book({ id: 'pf_paper', name: 'Practice' }),
              book({ id: 'pf_live', name: 'Real', trading: 'live' }),
            ]),
            selectedId: computed(() => 'pf_paper'),
            query: () => ({}),
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    vi.spyOn(TestBed.inject(SessionService), 'can').mockReturnValue(true);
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
    // Real money is brass: its amount and its Approve, with the LIVE stamp.
    expect(live.querySelector('app-mode-stamp')?.textContent).toContain('LIVE');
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

  it('words the count', () => {
    expect(waitingLine(1, 0)).toBe('1 order waits for you.');
    expect(waitingLine(0, 2)).toBe('2 suggested orders wait for you.');
  });
});
