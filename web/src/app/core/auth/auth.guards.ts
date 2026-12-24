import { inject } from '@angular/core';
import {
  type ActivatedRouteSnapshot,
  type CanActivateFn,
  RedirectCommand,
  Router,
  type Routes,
} from '@angular/router';

import { TimeZoneService } from '../format/time-zone.service';
import { LanguageService } from '../i18n/language.service';
import { SessionService } from './session.service';

/**
 * A return path from `?next=`, kept only when it stays inside the app
 * (no other origin, no protocol-relative `//host`, not the sign-in pages).
 */
export function safeNext(next: string | null | undefined): string {
  if (!next || !next.startsWith('/') || next.startsWith('//') || next.startsWith('/\\')) {
    return '/';
  }
  for (const page of ['/login', '/landing']) {
    if (next === page || next.startsWith(`${page}?`) || next.startsWith(`${page}/`)) return '/';
  }
  return next;
}

/** The only page of a deputy (REQ-OPS-ABS-1). */
export const DEPUTY_PATH = '/deputy';

function isDeputyPage(url: string): boolean {
  return url.split(/[?#]/, 1)[0] === DEPUTY_PATH;
}

/**
 * Every app page: signed in (session or API token), or reads are open (dev
 * profile, the console then works read-only as before). Otherwise the
 * landing page signs them in, and they come back here afterwards.
 */
export const authGuard: CanActivateFn = async (_route, state) => {
  const session = inject(SessionService);
  const router = inject(Router);
  const language = inject(LanguageService);
  const zone = inject(TimeZoneService);
  const status = await session.load();
  switch (status) {
    case 'signed-in':
      // The account's language and its text first: pages read it when built.
      zone.followAccount();
      await language.followAccount();
      // A deputy has one page. The server refuses them everything else.
      return session.me()?.role === 'deputy' && !isDeputyPage(state.url)
        ? router.parseUrl(DEPUTY_PATH)
        : true;
    case 'open':
    case 'unreachable':
      return true;
    case 'mfa-pending':
      return router.createUrlTree(['/login'], {
        queryParams: { step: 'code', next: state.url },
      });
    default:
      // The landing page signs people in; /login stays for deep links and
      // the second factor.
      return router.createUrlTree(['/landing'], {
        queryParams: state.url === '/' ? {} : { next: state.url },
      });
  }
};

/** Where anyone who may not open a page lands (m10): one plain "No access" page. */
export const NO_ACCESS_PATH = '/no-access';

/**
 * Admin pages (users, the dashboard). Everyone else sees the one "No
 * access" page, at the address they asked for, instead of a silent jump.
 */
export const adminGuard: CanActivateFn = async () => {
  const session = inject(SessionService);
  const router = inject(Router);
  await session.load();
  if (session.isAdmin()) return true;
  return new RedirectCommand(router.parseUrl(NO_ACCESS_PATH), { skipLocationChange: true });
};

/**
 * The page on screen is an admin page and the person is no longer an admin
 * (REQ-UX-ROLE-9): show the one "No access" page at the same address.
 */
export function leaveLostAdminPage(router: Router, session: SessionService): void {
  if (session.isAdmin()) return;
  let route: ActivatedRouteSnapshot | null = router.routerState.snapshot.root;
  while (route) {
    if (route.routeConfig?.canActivate?.includes(adminGuard)) {
      void router.navigateByUrl(NO_ACCESS_PATH, { skipLocationChange: true });
      return;
    }
    route = route.firstChild;
  }
}

/**
 * Steps of the sign-in page for someone who is signed in already. Never send
 * them back from these: `consentGuard` and the password guard send signed-in
 * people there, so sending them back would loop.
 */
const SIGNED_IN_STEPS: readonly string[] = ['consent', 'new-password'];

/**
 * The sign-in page: someone already signed in goes where they were heading,
 * unless a step there still waits for them (a notice, their own password).
 * The page itself moves on when nothing is due.
 */
export const guestGuard: CanActivateFn = async (route) => {
  const session = inject(SessionService);
  const router = inject(Router);
  const status = await session.load();
  if (status !== 'signed-in') return true;
  if (SIGNED_IN_STEPS.includes(route.queryParamMap.get('step') ?? '')) return true;
  return router.parseUrl(safeNext(route.queryParamMap.get('next')));
};

/**
 * Put `authGuard` first on every top-level route, except those marked
 * `data: { public: true }` (sign-in). Applied once in app.config.ts, so a
 * new page is protected without remembering to.
 */
export function protectRoutes(routes: Routes): Routes {
  return routes.map((route) =>
    route.data?.['public'] || route.redirectTo !== undefined
      ? route
      : { ...route, canActivate: [authGuard, ...(route.canActivate ?? [])] },
  );
}
