import { HttpErrorResponse, type HttpInterceptorFn, type HttpRequest } from '@angular/common/http';
import { Injector, inject } from '@angular/core';
import { Router } from '@angular/router';
import { catchError, from, switchMap, throwError } from 'rxjs';

import { FormKeeperService } from '../forms/form-keeper.service';
import { toApiError } from '../http/api-error';
import { isApiRequest, quietError } from '../http/interceptors';
import { ToastService } from '../notify/toast.service';
import { leaveLostAdminPage } from './auth.guards';
import { AuthTokenService } from './auth-token.service';
import { SessionService } from './session.service';
import { SigningOut } from './signing-out';
import { StepUpService } from './step-up.service';

const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS']);
export const CSRF_HEADER = 'X-CSRF-Token';
const LOGOUT = '/api/auth/logout';

/** Sign-in routes explain their own failures; never redirect from them. */
const SELF_HANDLED =
  /^\/api\/auth\/(login|logout|me|check|mfa\/|signup|password\/|legal\/|contact|consents|invite\/)/;

function pathOf(url: string): string {
  try {
    return new URL(url, window.location.origin).pathname;
  } catch {
    return url.split('?')[0];
  }
}

/**
 * The browser-session side of every API call:
 *
 * - adds `X-CSRF-Token` to unsafe same-origin `/api/` requests that ride on
 *   the session cookie (not when an API token is sent instead);
 * - 401 `mfa_required`: the second factor is missing, go to the code screen;
 * - 401 on a session that was signed in: it expired, go to sign-in;
 * - 401 with the tab's API token: it was revoked, forget it and go to sign-in;
 * - a half-filled form on the page is put aside first (`FormKeeperService`);
 * - while the person signs out, every other call is dropped (`SigningOut`);
 * - 403 `step_up_required`: ask for a fresh code, then retry once (a
 *   cancelled prompt fails quietly, without an error toast);
 * - 403 `consent_required`: the Terms, Privacy or Risk notice changed;
 *   go to the consent step and come back to this page (open sign-up, 5.8).
 * - 403 `password_change_required`: the person still has the first password
 *   an admin set; go and choose their own (REQ-ACCT-AUTH-12).
 * - 403 `forbidden`: an admin may have changed the role. Ask who we are
 *   again, so the nav drops the lost pages and actions, leave an admin
 *   page for "No access", and say "You do not have access to this" once
 *   per burst, not once per failed call (REQ-UX-ROLE-9).
 *
 * Registered after the error interceptor, so it sees failures first and a
 * step-up that succeeds is never toasted.
 */
export const sessionInterceptor: HttpInterceptorFn = (req, next) => {
  if (!isApiRequest(req)) return next(req);
  const session = inject(SessionService);
  const injector = inject(Injector);
  const bearer = req.headers.has('Authorization');

  const withCsrf = (r: HttpRequest<unknown>): HttpRequest<unknown> => {
    if (SAFE_METHODS.has(r.method) || bearer) return r;
    const token = session.csrfToken();
    return token ? r.clone({ setHeaders: { [CSRF_HEADER]: token } }) : r;
  };

  const sent = next(withCsrf(req));
  if (pathOf(req.url) === LOGOUT) return sent;
  return sent.pipe(
    inject(SigningOut).drop(),
    catchError((err: unknown) => {
      if (!(err instanceof HttpErrorResponse) || SELF_HANDLED.test(pathOf(req.url))) {
        return throwError(() => err);
      }

      if (bearer) {
        // The tab's API token was revoked or expired (UX-39): forget it and sign in.
        const tokens = injector.get(AuthTokenService);
        const tabToken = tokens.token();
        if (
          err.status === 401 &&
          tabToken &&
          req.headers.get('Authorization') === `Bearer ${tabToken}`
        ) {
          injector.get(FormKeeperService).keep();
          tokens.clear();
          session.markSignedOut();
          const router = injector.get(Router);
          void router.navigate(['/login'], { queryParams: { next: router.url } });
        }
        return throwError(() => err);
      }

      const apiError = toApiError(err);
      const code = apiError.code;

      if (err.status === 403 && code === 'step_up_required' && !SAFE_METHODS.has(req.method)) {
        return from(injector.get(StepUpService).prompt()).pipe(
          // Cancelled: the trader knows, so no error toast on top (UX-38).
          switchMap((ok) => (ok ? next(withCsrf(req)) : throwError(() => quietError(err)))),
        );
      }

      const detail = apiError.problem['detail'];
      const consent =
        code === 'consent_required' ||
        (typeof detail === 'string' && detail.startsWith('consent_required'));
      if (err.status === 403 && consent) {
        injector.get(FormKeeperService).keep();
        session.markConsentDue();
        const router = injector.get(Router);
        void router.navigate(['/login'], { queryParams: { step: 'consent', next: router.url } });
        return throwError(() => quietError(err));
      }

      if (err.status === 403 && code === 'password_change_required') {
        session.markPasswordChangeDue();
        const router = injector.get(Router);
        const onIt = router.url.split('?')[0] === '/login';
        if (!onIt) {
          void router.navigate(['/login'], {
            queryParams: { step: 'new-password', next: router.url },
          });
        }
        return throwError(() => quietError(err));
      }

      if (err.status === 403 && code === 'forbidden') {
        // A refused write is toasted by the error interceptor: once per burst.
        const write = !SAFE_METHODS.has(req.method);
        const shown = write && session.noteForbidden();
        void session.recheckAccess().then((changed) => {
          if (!changed) return;
          // Reads are not toasted on their own, so a lost role says it here, once.
          if (session.noteForbidden()) {
            injector.get(ToastService).error(apiError.message, apiError.title);
          }
          leaveLostAdminPage(injector.get(Router), session);
        });
        return throwError(() => (write && !shown ? quietError(err) : err));
      }

      if (err.status === 401) {
        const router = injector.get(Router);
        const here = router.url;
        // The page is still there: put a half-filled form aside (REQ-ACCT-SESS-13).
        const keepForm = () => injector.get(FormKeeperService).keep();
        if (code === 'mfa_required') {
          keepForm();
          session.markMfaPending(apiError.nextStep);
          void router.navigate(['/login'], { queryParams: { step: 'code', next: here } });
        } else if (session.status() === 'signed-in') {
          keepForm();
          session.markSignedOut();
          void router.navigate(['/login'], { queryParams: { next: here } });
        }
      }
      return throwError(() => err);
    }),
  );
};
