import { inject } from '@angular/core';
import { type CanActivateFn, Router } from '@angular/router';

import { SessionService } from './session.service';

/**
 * Pages where a person closes a position, cancels, or stops trading. They
 * open while a notice waits: stopping never does (Owner S10). The server
 * still asks for the notice before anything that opens a position.
 */
const STOPPING_PAGES = ['/orders', '/tickets', '/ops/halts', '/deputy'] as const;

function canStopThere(url: string): boolean {
  const path = url.split(/[?#]/, 1)[0];
  return STOPPING_PAGES.some((page) => path === page || path.startsWith(`${page}/`));
}

/**
 * Every app page, after `authGuard`: someone signed in through the browser
 * who has not accepted the current Terms, Privacy notice or Risk notice goes
 * to the consent step of the sign-in page first, and comes back afterwards
 * (open sign-up, 5.8). There they can also say no and only read. Anyone
 * else passes; the server has the last word.
 */
export const consentGuard: CanActivateFn = async (_route, state) => {
  if (canStopThere(state.url)) return true;
  const session = inject(SessionService);
  const router = inject(Router);
  const status = await session.load();
  if (status !== 'signed-in' || !session.viaSession()) return true;
  // They chose to look around first. A change asks again (REQ-ACCT-REG-6).
  if (session.consentDeclined()) return true;
  const due = await session.loadConsents();
  if (!due.length) return true;
  return router.createUrlTree(['/login'], { queryParams: { step: 'consent', next: state.url } });
};
