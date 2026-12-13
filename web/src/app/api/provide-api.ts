import { provideHttpClient, withFetch, withInterceptors } from '@angular/common/http';
import type { EnvironmentProviders, Provider } from '@angular/core';

import { sessionInterceptor } from '../core/auth/session.interceptor';
import { firstScreenInterceptor } from '../core/http/first-screen';
import {
  authInterceptor,
  errorInterceptor,
  idempotencyInterceptor,
} from '../core/http/interceptors';
import { loadWatchInterceptor } from '../core/http/load-watch';
import { writeOutcomeInterceptor } from '../core/http/write-outcome';
import { provideHeyApiClient } from './generated/client/client.gen';
import { client } from './generated/client.gen';

/**
 * HTTP stack (token, idempotency key, error, load deadline, write outcome and
 * session interceptors) and the generated client bound to Angular's
 * HttpClient. The load and write interceptors sit inside the error
 * interceptor, so it toasts what they found. The session interceptor comes
 * inside those, so it sees failures before the error interceptor toasts them
 * (a step-up that succeeds is retried, never toasted). Innermost, the first
 * screen interceptor answers Today's first reads from their one stream. Tests use it too, followed by
 * provideHttpClientTesting().
 */
export function provideApi(): (Provider | EnvironmentProviders)[] {
  return [
    provideHttpClient(
      withFetch(),
      withInterceptors([
        authInterceptor,
        idempotencyInterceptor,
        errorInterceptor,
        loadWatchInterceptor,
        writeOutcomeInterceptor,
        sessionInterceptor,
        firstScreenInterceptor,
      ]),
    ),
    provideHeyApiClient(client),
  ];
}
