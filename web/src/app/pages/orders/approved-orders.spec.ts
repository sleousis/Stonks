import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { TicketsService } from '../../api/tickets.service';
import { SessionService } from '../../core/auth/session.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { ApprovedOrders } from './approved-orders';

describe('ApprovedOrders', () => {
  it('keeps the approved orders when a refresh fails, and says so', async () => {
    const list = vi.fn(async () => [
      { id: 'tkt_1', ticker: 'AAPL.US', side: 'buy', quantity: 2, status: 'approved' },
    ]);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: TicketsService, useValue: { list } },
        { provide: HaltStateService, useValue: { active: () => [] } },
        { provide: SessionService, useValue: { me: () => null } },
      ],
    });
    const fixture = TestBed.createComponent(ApprovedOrders);
    const el = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
    expect(el.textContent).toContain('AAPL.US');
    expect(el.querySelector('app-refresh-note')).toBeNull();

    list.mockRejectedValueOnce(new Error('busy'));
    (fixture.componentInstance as unknown as { read: { reload(): void } }).read.reload();
    await fixture.whenStable();
    expect(el.textContent).toContain('AAPL.US');
    expect(el.querySelector('app-refresh-note')).not.toBeNull();
    expect(el.querySelector('app-error-state')).toBeNull();
  });
});
