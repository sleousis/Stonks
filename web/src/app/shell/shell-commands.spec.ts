import { provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { HaltView, MeView } from '../api/models';
import { provideApi } from '../api/provide-api';
import { type Permission, allowed } from '../core/auth/permissions';
import { SessionService } from '../core/auth/session.service';
import { CommandRegistry, commandScore } from '../core/commands/command-registry';
import { searchWords } from '../core/commands/search-words';
import { ShortcutsService } from '../core/commands/shortcuts.service';
import { HaltStateService } from '../core/halts/halt-state.service';
import { activeLanguage } from '../core/i18n/language';
import { LANGUAGE_STORAGE_KEY } from '../core/i18n/language.service';
import { StopTradingService } from '../core/halts/stop-trading.service';
import { ADMIN, TRADER } from '../../testing/auth-fixtures';
import { registerShellCommands } from './shell-commands';

describe('registerShellCommands', () => {
  const me = signal<MeView | null>(TRADER);
  let registry: CommandRegistry;
  let shortcuts: ShortcutsService;

  beforeEach(() => {
    me.set(TRADER);
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
        {
          provide: SessionService,
          useValue: {
            me,
            canRead: () => true,
            isAdmin: () => me()?.role === 'admin',
            can: (p: Permission) => allowed(me(), p),
            csrfToken: () => null,
          },
        },
      ],
    });
    TestBed.runInInjectionContext(() => registerShellCommands());
    registry = TestBed.inject(CommandRegistry);
    shortcuts = TestBed.inject(ShortcutsService);
  });

  const labels = () => registry.available().map((c) => c.label);
  const best = (q: string) =>
    [...registry.available()]
      .map((c) => ({ c, s: commandScore(q, c.label, searchWords(c)) }))
      .filter((x) => x.s > 0)
      .sort((a, b) => b.s - a.s)[0]?.c.label;

  it("'run' finds Trading runs; a non-admin's palette has no /admin/users (UX-41)", () => {
    expect(best('run')).toBe('Trading runs');
    const ids = registry.available().map((c) => c.id);
    expect(ids).not.toContain('page./admin/users');
    expect(ids).not.toContain('page./ops/schedule');
    for (const label of labels()) {
      expect(label).not.toMatch(/\bticks?\b|\bingest|\bshadow\b/i);
    }
  });

  it('finds the Strategies views by their old names, keeping g b and g w (F2, F13)', () => {
    expect(best('leaderboard')).toBe('Ranked strategies');
    expect(best('trial results')).toBe('On trial');
    expect(best('trade costs')).toBe('Trade costs');
    const seq = (key: string) =>
      shortcuts.allSequences.find((s) => s.prefix === 'g' && s.key === key);
    expect(seq('b')?.path).toBe('/strategies?view=ranked');
    expect(seq('w')?.path).toBe('/strategies?view=on-trial');
    // Any trader may approve, so a trader finds the approval check (S10).
    expect(labels()).toContain('To review');
    expect(best('approval check')).toBe('To review');
    expect(seq('g')?.path).toBe('/strategies?view=review');
  });

  it('opens Price alerts, not Watchlists, for "price alert" (REQ-UX-NAV-14)', () => {
    expect(best('price alert')).toBe('Price alerts');
    expect(best('price alerts')).toBe('Price alerts');
    expect(best('watchlist')).toBe('Watchlists');
  });

  it('lists every page of the new structure, words without "Research" or "Insights"', () => {
    me.set(ADMIN);
    expect(labels()).toEqual(
      expect.arrayContaining([
        'Watchlists',
        'Dashboard',
        'People',
        'Settings',
        'Strategy Studio',
        'Universes',
        'Model versions',
        'Stop and resume',
        'Halts',
        'Approvals',
        'Broker connections',
        'Data quality',
      ]),
    );
    for (const old of [
      'Lists',
      'Users',
      'System settings',
      'Leaderboard',
      'Trial results',
      'Strategy review',
      'Insights',
    ]) {
      expect(labels()).not.toContain(old);
    }
  });

  it('follows the signed-in user: admin pages and g r appear for an admin, reactively', () => {
    const gr = () => shortcuts.allSequences.find((s) => s.prefix === 'g' && s.key === 'r');
    expect(gr()).toBeUndefined();
    expect(labels()).not.toContain('Try a dry run');
    me.set(ADMIN);
    expect(registry.available().map((c) => c.id)).toContain('page./admin/users');
    expect(gr()?.path).toBe('/admin/users');
    expect(labels()).toContain('Try a dry run');
  });

  it('a hidden g sequence does nothing', () => {
    const press = (key: string, at: number) =>
      shortcuts.handle(new KeyboardEvent('keydown', { key, cancelable: true }), at);
    press('g', 1000);
    expect(press('r', 1100)).toBe(false);
  });

  it('still finds Notifications with g n, though the rail leaves it to the bell (FR-08)', () => {
    expect(labels()).toContain('Notifications');
    expect(labels()).toContain('Alert settings');
    const gn = shortcuts.allSequences.find((s) => s.prefix === 'g' && s.key === 'n');
    expect(gn?.path).toBe('/notifications');
  });

  it('gives g t to the Journal, which holds Trade costs now (F16)', () => {
    const gt = shortcuts.allSequences.find((s) => s.prefix === 'g' && s.key === 't');
    expect(gt?.path).toBe('/journal');
  });

  it('offers admins Add person and Back up now (F136)', () => {
    expect(labels()).not.toContain('Add person');
    expect(labels()).not.toContain('Back up now');
    me.set(ADMIN);
    expect(labels()).toContain('Add person');
    expect(labels()).toContain('Back up now');
  });

  it('offers Resume trading only while something is halted (F136)', () => {
    me.set(ADMIN);
    expect(labels()).not.toContain('Resume trading');
    TestBed.inject(HaltStateService).add({
      id: 1,
      kind: 'kill',
      scope: 'global',
      halt: 'all',
      active: true,
    } as HaltView);
    expect(labels()).toContain('Resume trading');
  });

  it("keeps Stop trading out of a new trader's palette, with nothing to stop (NB-15)", () => {
    expect(labels()).not.toContain('Stop trading');
  });

  it('Stop trading opens the kill switch sheet', async () => {
    me.set(ADMIN);
    const stop = registry.available().find((c) => c.label === 'Stop trading')!;
    await stop.run();
    expect(TestBed.inject(StopTradingService).open()).toBe(true);
  });

  it('offers the switch to the other language, and switches in place (I18N-9)', async () => {
    try {
      activeLanguage.set('en');
      expect(best('greek')).toBe('Switch to Greek');
      expect(best('γλώσσα')).toBe('Switch to Greek');
      expect(labels()).not.toContain('Switch to English');
      await registry
        .available()
        .find((c) => c.id === 'action.language.el')!
        .run();
      expect(activeLanguage()).toBe('el');
      expect(document.documentElement.lang).toBe('el');
      expect(labels()).toContain('Switch to English');
      expect(labels()).not.toContain('Switch to Greek');
      expect(best('english')).toBe('Switch to English');
      await registry
        .available()
        .find((c) => c.id === 'action.language.en')!
        .run();
      expect(activeLanguage()).toBe('en');
    } finally {
      localStorage.removeItem(LANGUAGE_STORAGE_KEY);
      activeLanguage.set('en');
      document.documentElement.lang = 'en';
    }
  });
});
