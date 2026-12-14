import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { MeView } from '../api/models';
import { type Permission, allowed } from '../core/auth/permissions';
import { SessionService } from '../core/auth/session.service';
import { FeatureFlagsService } from '../core/features/feature-flags.service';
import { TicketCountService } from '../core/tickets/ticket-count.service';
import { WhatsNewDot } from '../core/whats-new/whats-new-dot';
import { TRADER } from '../../testing/auth-fixtures';
import { BottomNav } from './bottom-nav';
import { StopTradingVisibility } from './stop-visibility';

const VIEWER: MeView = { ...TRADER, role: 'viewer', scopes: ['read'] };

@Component({ selector: 'app-blank', template: '<h1>Page</h1>' })
class Blank {}

describe('BottomNav', () => {
  const me = signal<MeView | null>(TRADER);
  const waiting = signal(0);
  const news = signal(false);
  const session = {
    me,
    canRead: () => true,
    isAdmin: () => me()?.role === 'admin',
    can: (p: Permission) => allowed(me(), p),
    logout: vi.fn(),
  };

  beforeEach(() => {
    me.set(TRADER);
    waiting.set(0);
    news.set(false);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([{ path: '**', component: Blank }]),
        { provide: SessionService, useValue: session },
        { provide: TicketCountService, useValue: { waiting, watch: vi.fn() } },
        { provide: WhatsNewDot, useValue: { show: news, watch: vi.fn() } },
        { provide: FeatureFlagsService, useValue: { on: () => true } },
        { provide: StopTradingVisibility, useValue: { show: () => true } },
      ],
    });
  });

  function orders(): HTMLAnchorElement {
    const fixture = TestBed.createComponent(BottomNav);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    return [...el.querySelectorAll<HTMLAnchorElement>('nav.bottom-nav a.tab')].find((a) =>
      a.textContent?.includes('Orders'),
    )!;
  }

  it('opens Approvals from the Orders tab while orders wait, where the badge points', () => {
    waiting.set(3);
    const tab = orders();
    expect(tab.getAttribute('href')).toBe('/orders/approvals');
    expect(tab.querySelector('.tab-badge')?.textContent?.trim()).toBe('3');
  });

  it("marks More and What's new while there is something to read (REQ-UX-NEWS-4)", () => {
    news.set(true);
    const fixture = TestBed.createComponent(BottomNav);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const more = el.querySelector('button[data-open-nav]')!;
    expect(more.querySelector('.unseen-dot')).not.toBeNull();
    expect(more.textContent).toContain('(new updates to read)');
    const marked = [...el.querySelectorAll('.account li a')].filter((a) =>
      a.querySelector('.unseen-dot'),
    );
    expect(marked.map((a) => a.getAttribute('href'))).toEqual(['/whats-new']);
    news.set(false);
    fixture.detectChanges();
    expect(el.querySelector('.unseen-dot')).toBeNull();
  });

  it('opens the Orders list when nothing waits', () => {
    const tab = orders();
    expect(tab.getAttribute('href')).toBe('/orders');
    expect(tab.querySelector('.tab-badge')).toBeNull();
  });

  it('opens the Orders list for a viewer, who approves nothing', () => {
    me.set(VIEWER);
    waiting.set(2);
    expect(orders().getAttribute('href')).toBe('/orders');
  });
});
