import { HttpErrorResponse, type HttpInterceptorFn, HttpResponse } from '@angular/common/http';
import { inject } from '@angular/core';
import { tap } from 'rxjs';

import { ConnectivityService } from '../pwa/connectivity.service';
import { toApiError } from './api-error';
import { isApiRequest } from './interceptors';

/**
 * Tells `ConnectivityService` what each API call says about the connection:
 * any answer from Stonks, an error included, means it is there; a call that
 * got none makes it ask at once (REQ-QUAL-RES-12). Registered last, so it
 * sees the plain answer before another interceptor changes it, and only calls
 * that really went to Stonks: never a copy the first screen stream kept.
 */
export const contactInterceptor: HttpInterceptorFn = (req, next) => {
  if (!isApiRequest(req)) return next(req);
  const connectivity = inject(ConnectivityService);
  return next(req).pipe(
    tap({
      next: (event) => {
        if (event instanceof HttpResponse) connectivity.answered();
      },
      error: (err: unknown) => {
        if (!(err instanceof HttpErrorResponse)) return;
        if (toApiError(err).isNetwork) connectivity.suspect();
        else connectivity.answered();
      },
    }),
  );
};
