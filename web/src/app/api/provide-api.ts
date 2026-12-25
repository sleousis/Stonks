import { provideHttpClient, withFetch, withInterceptors } from '@angular/common/http';
import type { EnvironmentProviders, Provider } from '@angular/core';

import { sessionInterceptor } from '../core/auth/session.interceptor';
import { formErrorsInterceptor } from '../core/forms/form-focus.service';
import { firstScreenInterceptor } from '../core/http/first-screen';
import {
  authInterceptor,
  errorInterceptor,
  idempotencyInterceptor,
} from '../core/http/interceptors';
import { actionFeedbackInterceptor } from '../core/feedback/action-feedback.service';
import { contactInterceptor } from '../core/http/contact';
import { loadWatchInterceptor } from '../core/http/load-watch';
import { retryInterceptor } from '../core/http/retry';
import { serverClockInterceptor } from '../core/http/server-clock';
import { slowReadInterceptor } from '../core/http/slow-read';
import { writeOutcomeInterceptor } from '../core/http/write-outcome';
import { provideHeyApiClient } from './generated/client/client.gen';
import { client } from './generated/client.gen';

/**
 * HTTP stack (token, idempotency key, error, load deadline, slow read, retry,
 * write outcome and session interceptors) and the generated client bound to
 * Angular's HttpClient. The load, retry and write interceptors sit inside the
 * error interceptor, so it toasts what they found, and only once retries ran
 * out. The session interceptor comes last so it sees failures before the error
 * interceptor toasts them (a step-up that succeeds is retried, never toasted),
 * but for the server clock interceptor, which reads the server's time off every
 * answer (REQ-UX-RESIL-10), the first screen interceptor, which answers Today's
 * first reads from their one stream, and the contact interceptor, innermost,
 * which tells the connection watch whether Stonks answered: an answer kept from
 * that stream never reaches it (REQ-QUAL-RES-12). The action feedback
 * interceptor comes first: it marks the tapped button. The form errors
 * interceptor marks the fields a refused write names. Tests use it too,
 * followed by provideHttpClientTesting().
 */
export function provideApi(): (Provider | EnvironmentProviders)[] {
  return [
    provideHttpClient(
      withFetch(),
      withInterceptors([
        actionFeedbackInterceptor,
        authInterceptor,
        idempotencyInterceptor,
        formErrorsInterceptor,
        errorInterceptor,
        loadWatchInterceptor,
        slowReadInterceptor,
        retryInterceptor,
        writeOutcomeInterceptor,
        sessionInterceptor,
        serverClockInterceptor,
        firstScreenInterceptor,
        contactInterceptor,
      ]),
    ),
    provideHeyApiClient(client),
  ];
}
