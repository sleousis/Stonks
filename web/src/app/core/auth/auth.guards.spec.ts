import { TestBed } from '@angular/core/testing';
import {
  type ActivatedRouteSnapshot,
  type CanActivateFn,
  type RouterStateSnapshot,
  RedirectCommand,
  Router,
  UrlTree,
  provideRouter,
} from '@angular/router';

import type { MeView } from '../../api/models';
import { ADMIN, TRADER } from '../../../testing/auth-fixtures';
import { LanguageService } from '../i18n/language.service';
import { TimeZoneService } from '../format/time-zone.service';
import { adminGuard, authGuard, guestGuard, protectRoutes, safeNext } from './auth.guards';
import { type SessionStatus, SessionService } from './session.service';

/** A SessionService stand-in whose load() answers with a fixed status. */
function fakeSession(status: SessionStatus, me: MeView | null = null) {
  return {
    load: vi.fn(async () => status),
    status: () => status,
    me: () => me,
    isAdmin: () => me?.role === 'admin',
  };
}

describe('auth guards', () => {
  const language = { followAccount: vi.fn(async () => undefined) };
  const zone = { followAccount: vi.fn() };
  beforeEach(() => {
    language.followAccount.mockClear();
    zone.followAccount.mockClear();
  });

  function run(
    guard: CanActivateFn,
    session: ReturnType<typeof fakeSession>,
    url = '/lab',
    query: Record<string, string> = {},
  ) {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: SessionService, useValue: session },
        { provide: LanguageService, useValue: language },
        { provide: TimeZoneService, useValue: zone },
      ],
    });
    const route = {
      queryParamMap: new Map(Object.entries(query)),
    } as unknown as ActivatedRouteSnapshot;
    return TestBed.runInInjectionContext(() => guard(route, { url } as RouterStateSnapshot));
  }

  function serialize(result: unknown): string {
    expect(result).toBeInstanceOf(UrlTree);
    return TestBed.inject(Router).serializeUrl(result as UrlTree);
  }

  describe('authGuard', () => {
    it('lets signed-in people through', async () => {
      expect(await run(authGuard, fakeSession('signed-in', TRADER))).toBe(true);
    });

    it('builds the page only once the account language and zone are in place', async () => {
      expect(await run(authGuard, fakeSession('signed-in', TRADER))).toBe(true);
      expect(language.followAccount).toHaveBeenCalledTimes(1);
      expect(zone.followAccount).toHaveBeenCalledTimes(1);
    });

    it('keeps a deputy on their one page (REQ-OPS-ABS-2)', async () => {
      const deputy = fakeSession('signed-in', { ...TRADER, role: 'deputy' });
      expect(serialize(await run(authGuard, deputy, '/orders?x=1'))).toBe('/deputy');
      TestBed.resetTestingModule();
      expect(await run(authGuard, deputy, '/deputy')).toBe(true);
    });

    it('lets people through when reads are open (dev) or the API is down', async () => {
      expect(await run(authGuard, fakeSession('open'))).toBe(true);
      TestBed.resetTestingModule();
      expect(await run(authGuard, fakeSession('unreachable'))).toBe(true);
    });

    it('sends signed-out people to the landing page and back afterwards', async () => {
      expect(serialize(await run(authGuard, fakeSession('signed-out')))).toBe(
        '/landing?next=%2Flab',
      );
      TestBed.resetTestingModule();
      expect(serialize(await run(authGuard, fakeSession('signed-out'), '/'))).toBe('/landing');
    });

    it('sends a pending second factor to the code screen', async () => {
      expect(serialize(await run(authGuard, fakeSession('mfa-pending')))).toBe(
        '/login?step=code&next=%2Flab',
      );
    });
  });

  describe('adminGuard', () => {
    it('lets admins through', async () => {
      expect(await run(adminGuard, fakeSession('signed-in', ADMIN))).toBe(true);
    });

    it('shows everyone else the No access page, keeping the address (m10)', async () => {
      const result = await run(adminGuard, fakeSession('signed-in', TRADER));
      expect(result).toBeInstanceOf(RedirectCommand);
      const command = result as RedirectCommand;
      expect(serialize(command.redirectTo)).toBe('/no-access');
      expect(command.navigationBehaviorOptions?.skipLocationChange).toBe(true);
    });
  });

  describe('guestGuard', () => {
    it('shows sign-in to signed-out people', async () => {
      expect(await run(guestGuard, fakeSession('signed-out'))).toBe(true);
    });

    it('sends signed-in people home', async () => {
      expect(serialize(await run(guestGuard, fakeSession('signed-in', TRADER)))).toBe('/');
    });

    it('opens the consent step to signed-in people, or the two guards loop for ever', async () => {
      const query = { step: 'consent', next: '/lab' };
      const session = fakeSession('signed-in', TRADER);
      expect(await run(guestGuard, session, '/login?step=consent&next=%2Flab', query)).toBe(true);
    });

    it('opens the new-password step to signed-in people', async () => {
      const query = { step: 'new-password' };
      expect(await run(guestGuard, fakeSession('signed-in', TRADER), '/login', query)).toBe(true);
    });
  });
});

describe('protectRoutes', () => {
  it('guards every top-level route except public ones', () => {
    const routes = protectRoutes([
      { path: 'lab' },
      { path: 'login', data: { public: true } },
      { path: 'x', canActivate: [() => true] },
      { path: 'old', redirectTo: 'lab' },
    ]);
    expect(routes[3].canActivate).toBeUndefined();
    expect(routes[0].canActivate).toEqual([authGuard]);
    expect(routes[1].canActivate).toBeUndefined();
    expect(routes[2].canActivate).toHaveLength(2);
    expect(routes[2].canActivate?.[0]).toBe(authGuard);
  });
});

describe('safeNext', () => {
  it('keeps same-app paths only', () => {
    expect(safeNext('/lab?x=1')).toBe('/lab?x=1');
    expect(safeNext(null)).toBe('/');
    expect(safeNext('https://evil.example')).toBe('/');
    expect(safeNext('//evil.example')).toBe('/');
    expect(safeNext('/\\evil.example')).toBe('/');
    expect(safeNext('/login?next=/x')).toBe('/');
    expect(safeNext('/landing')).toBe('/');
    expect(safeNext('/landing?next=/x')).toBe('/');
  });
});
