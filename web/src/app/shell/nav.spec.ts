import { Component, signal } from '@angular/core';
import { activeLanguage } from '../core/i18n/language';
import { loadGreek } from '../core/i18n/translate';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import type { MeView } from '../api/models';
import { type Permission, allowed } from '../core/auth/permissions';
import { SessionService } from '../core/auth/session.service';
import { type Feature, FeatureFlagsService } from '../core/features/feature-flags.service';
import { TicketCountService } from '../core/tickets/ticket-count.service';
import { ADMIN, TRADER } from '../../testing/auth-fixtures';
import { tick } from '../../testing/http';
import { Nav, NavState } from './nav';
import { StopTradingVisibility } from './stop-visibility';
import { WorkspaceMenu } from './workspace-menu';
import { WorkspaceTabs } from './workspace-tabs';

const VIEWER: MeView = { ...TRADER, role: 'viewer', scopes: ['read'] };

@Component({ selector: 'app-blank', template: '<h1>Page</h1>' })
class Blank {}

describe('navigation', () => {
  const me = signal<MeView | null>(null);
  const canRead = signal(true);
  const session = {
    me,
    canRead,
    isAdmin: () => me()?.role === 'admin',
    can: (p: Permission) => allowed(me(), p),
  };

  const waiting = signal(0);
  const off = signal<ReadonlySet<Feature>>(new Set());
  const stopShown = signal(true);
  let watch: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    waiting.set(0);
    canRead.set(true);
    off.set(new Set());
    stopShown.set(true);
    watch = vi.fn();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([{ path: '**', component: Blank }]),
        { provide: SessionService, useValue: session },
        { provide: TicketCountService, useValue: { waiting, watch } },
        { provide: FeatureFlagsService, useValue: { on: (f: Feature) => !off().has(f) } },
        { provide: StopTradingVisibility, useValue: { show: stopShown } },
      ],
    });
  });

  function render(user: MeView | null) {
    me.set(user);
    const fixture = TestBed.createComponent(Nav);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function group(el: HTMLElement, title: string): string[] {
    const g = [...el.querySelectorAll<HTMLElement>('section.group')].find(
      (d) => d.querySelector('.name')?.textContent === title,
    );
    if (!g) return [];
    return [...g.querySelectorAll('ul a span')].map((s) => s.textContent ?? '');
  }

  function groups(el: HTMLElement): string[] {
    return [...el.querySelectorAll('section.group .name')].map((n) => n.textContent ?? '');
  }

  function all(el: HTMLElement): string[] {
    return [...el.querySelectorAll('ul a span')].map((s) => s.textContent ?? '');
  }

  describe('All pages (the More sheet)', () => {
    it('lists a trader Markets first, then Trade, Strategies and Portfolio', () => {
      const el = render(TRADER);
      expect(groups(el)).toEqual(['Markets', 'Trade', 'Strategies', 'Portfolio']);
      expect(group(el, 'Trade')).toEqual(['Today', 'Orders', 'Journal']);
      expect(group(el, 'Markets')).toEqual([
        'Charts',
        'Watchlists',
        'Calendar',
        'Screener',
        'Options',
      ]);
      expect(group(el, 'Strategies')).toEqual([
        'Strategies',
        'Strategy Studio',
        'Lab',
        'Universes',
        'Assistant',
      ]);
      expect(group(el, 'Portfolio')).toEqual([
        'Overview',
        'Portfolios',
        'Regular investing',
        'Going live',
        'Stop and resume',
      ]);
    });

    it('shows every group open as one list, so any page is 2 taps (ux-ease, Navigation)', async () => {
      me.set(TRADER);
      await TestBed.inject(Router).navigateByUrl('/charts');
      const fixture = TestBed.createComponent(Nav);
      fixture.detectChanges();
      const el = fixture.nativeElement as HTMLElement;
      // No folding groups: plain headings, every link visible.
      expect(el.querySelectorAll('details, summary').length).toBe(0);
      expect([...el.querySelectorAll('h3 .name')].map((h) => h.textContent)).toEqual([
        'Markets',
        'Trade',
        'Strategies',
        'Portfolio',
      ]);
      expect(all(el)).toContain('Watchlists');
      expect(all(el)).toContain('Stop and resume');
    });

    it('puts System first for admins and Markets first for everyone else', () => {
      expect(groups(render(ADMIN))[0]).toBe('System');
    });

    it('never links a trader to an admin page (F11)', () => {
      const hrefs = [...render(TRADER).querySelectorAll('a')].map((a) => a.getAttribute('href'));
      for (const path of [
        '/ops/schedule',
        '/data',
        '/health',
        '/strategies/models',
        '/ops/settings',
      ]) {
        expect(hrefs).not.toContain(path);
      }
    });

    it('hides features the server has off (F42, AO-11)', () => {
      off.set(new Set(['assistant', 'options', 'intraday', 'models']));
      const el = render(ADMIN);
      expect(all(el)).not.toContain('Assistant');
      expect(all(el)).not.toContain('Options');
      expect(group(el, 'System')).not.toContain('Intraday engine');
      expect(group(el, 'Strategies')).not.toContain('Model versions');
    });

    it('a viewer does not see Schedule, nor the build tools or Universes', () => {
      const labels = all(render(VIEWER));
      for (const hidden of ['Schedule', 'People', 'Strategy Studio', 'Lab', 'Universes']) {
        expect(labels).not.toContain(hidden);
      }
      expect(labels).toContain('Strategies');
    });

    it('gives admins the System workspace, and Model versions under Strategies', () => {
      const el = render(ADMIN);
      expect(groups(el)).toEqual(['System', 'Trade', 'Markets', 'Strategies', 'Portfolio']);
      expect(group(el, 'System')).toEqual([
        'Dashboard',
        'Schedule',
        'Jobs',
        'Data',
        'Intraday engine',
        'Halts',
        'People',
        'Settings',
      ]);
      expect(group(el, 'Strategies')).toContain('Model versions');
      expect(group(el, 'Portfolio')).toContain('Stop and resume');
    });

    it('hides Stop and resume while there is nothing to stop (F101)', () => {
      stopShown.set(false);
      expect(group(render(TRADER), 'Portfolio')).toEqual([
        'Overview',
        'Portfolios',
        'Regular investing',
        'Going live',
      ]);
    });

    it('shows everything under open reads (dev, nobody signed in)', () => {
      expect(group(render(null), 'System')).toContain('Schedule');
    });

    it('badges Orders and the Trade group with the tickets that wait, in words (F1)', () => {
      waiting.set(3);
      const el = render(TRADER);
      const link = el.querySelector<HTMLAnchorElement>('a[href="/orders"]')!;
      expect(link.querySelector('.count-badge')?.textContent?.trim()).toBe('3');
      expect(link.querySelector('.count-badge')?.getAttribute('aria-hidden')).toBe('true');
      expect(link.getAttribute('aria-label')).toBe('Orders, 3 tickets waiting');
      // Every group is open, so the badge sits on Orders only, never twice.
      expect(el.querySelectorAll('.count-badge').length).toBe(1);
      expect(watch).toHaveBeenCalled();
    });

    it('shows no badge when nothing waits', () => {
      const link = render(TRADER).querySelector<HTMLAnchorElement>('a[href="/orders"]')!;
      expect(link.querySelector('.count-badge')).toBeNull();
      expect(link.getAttribute('aria-label')).toBeNull();
    });

    it('polls nothing until the API answers, as with a first password to replace (REQ-ACCT-AUTH-12)', () => {
      canRead.set(false);
      render(TRADER);
      expect(watch).not.toHaveBeenCalled();
      canRead.set(true);
      TestBed.tick();
      expect(watch).toHaveBeenCalledTimes(1);
    });

    it('does not poll tickets for a viewer, who cannot approve', () => {
      waiting.set(2);
      const link = render(VIEWER).querySelector<HTMLAnchorElement>('a[href="/orders"]')!;
      expect(link.querySelector('.count-badge')).toBeNull();
      expect(watch).not.toHaveBeenCalled();
    });
  });

  describe('workspace tabs and switcher', () => {
    async function go(url: string) {
      await TestBed.inject(Router).navigateByUrl(url);
      await tick();
    }

    it('shows the tabs of the workspace that holds the page, marking the page', async () => {
      me.set(TRADER);
      const fixture = TestBed.createComponent(WorkspaceTabs);
      await go('/strategies/momentum_1');
      fixture.detectChanges();
      const el = fixture.nativeElement as HTMLElement;
      expect(el.querySelector('nav')!.getAttribute('aria-label')).toBe('Strategies pages');
      const current = el.querySelector('a[aria-current="page"]')!;
      expect(current.textContent).toContain('Strategies');
      await go('/orders/fills');
      fixture.detectChanges();
      expect(el.querySelector('nav')!.getAttribute('aria-label')).toBe('Trade pages');
      expect(el.querySelector('a[aria-current="page"]')!.textContent).toContain('Orders');
    });

    it('names the tabs in Greek, the counted one too', async () => {
      me.set(TRADER);
      waiting.set(3);
      await loadGreek();
      activeLanguage.set('el');
      try {
        const fixture = TestBed.createComponent(WorkspaceTabs);
        await go('/orders');
        fixture.detectChanges();
        const el = fixture.nativeElement as HTMLElement;
        const nav = el.querySelector('nav')!.getAttribute('aria-label')!;
        const orders = el.querySelector('a[href="/orders"]')!;
        expect(orders.getAttribute('aria-label')).toBe('Εντολές, 3 δελτία περιμένουν');
        for (const said of [nav, orders.getAttribute('title')!]) expect(said).toMatch(/[Α-ω]/);
        expect(nav).not.toMatch(/pages|Trade/);
        expect(orders.getAttribute('title')).not.toContain('Shortcut');
        waiting.set(1);
        fixture.detectChanges();
        expect(orders.getAttribute('aria-label')).toBe('Εντολές, 1 δελτίο περιμένει');
      } finally {
        activeLanguage.set('en');
      }
    });

    it('hints the go-to shortcut on tabs and switcher links (old nav.ts:136)', async () => {
      me.set(TRADER);
      const tabs = TestBed.createComponent(WorkspaceTabs);
      await go('/strategies');
      tabs.detectChanges();
      const tab = [...(tabs.nativeElement as HTMLElement).querySelectorAll('a.tab')].find((a) =>
        a.textContent?.includes('Strategies'),
      )!;
      expect(tab.getAttribute('title')).toMatch(/^Shortcut: g \w$/);
      const menu = TestBed.createComponent(WorkspaceMenu);
      menu.detectChanges();
      const el = menu.nativeElement as HTMLElement;
      el.querySelector<HTMLButtonElement>('button[data-open-nav]')!.click();
      menu.detectChanges();
      const hints = [...el.querySelectorAll('.pages kbd')].map((k) => k.textContent?.trim());
      expect(hints.length).toBeGreaterThan(0);
      expect(hints.every((h) => /^g \w$/.test(h ?? ''))).toBe(true);
    });

    it('keeps the last workspace on an account page, with no tab row (avatar menu only)', async () => {
      me.set(TRADER);
      const state = TestBed.inject(NavState);
      await go('/insights');
      TestBed.tick();
      expect(state.current()).toBe('Portfolio');
      await go('/profile');
      TestBed.tick();
      expect(state.current()).toBe('Portfolio');
      expect(state.label()).toBe('Account');
      expect(state.tabView()).toBeNull();
    });

    it('marks no tab on an entry page such as Not found (F84)', async () => {
      me.set(TRADER);
      const fixture = TestBed.createComponent(WorkspaceTabs);
      await go('/charts');
      fixture.detectChanges();
      TestBed.tick();
      await go('/nowhere');
      TestBed.tick();
      fixture.detectChanges();
      const el = fixture.nativeElement as HTMLElement;
      expect(el.querySelector('nav')!.getAttribute('aria-label')).toBe('Markets pages');
      expect(el.querySelector('a[aria-current="page"]')).toBeNull();
    });

    it('marks Orders for an order opened from anywhere (F17)', async () => {
      me.set(TRADER);
      const fixture = TestBed.createComponent(WorkspaceTabs);
      await go('/orders/c-123');
      fixture.detectChanges();
      const el = fixture.nativeElement as HTMLElement;
      expect(el.querySelector('a[aria-current="page"]')!.textContent).toContain('Orders');
    });

    it('opens the switcher with every workspace for a trader', async () => {
      me.set(TRADER);
      const fixture = TestBed.createComponent(WorkspaceMenu);
      await go('/');
      fixture.detectChanges();
      const el = fixture.nativeElement as HTMLElement;
      const button = el.querySelector<HTMLButtonElement>('button[data-open-nav]')!;
      expect(button.textContent).toContain('Trade');
      expect(button.getAttribute('aria-expanded')).toBe('false');
      button.click();
      fixture.detectChanges();
      expect(button.getAttribute('aria-expanded')).toBe('true');
      const cells = [...el.querySelectorAll('.cell')];
      expect(cells.map((c) => c.querySelector('.name')!.textContent)).toEqual([
        'Trade',
        'Markets',
        'Strategies',
        'Portfolio',
      ]);
      expect(cells[0].classList).toContain('current');
      const strategies = cells[2].querySelector<HTMLAnchorElement>('a.head')!;
      expect(strategies.getAttribute('href')).toBe('/strategies');
      el.querySelector('.ws-menu')!.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }),
      );
      fixture.detectChanges();
      expect(el.querySelector('.ws-menu')).toBeNull();
    });
  });
});
