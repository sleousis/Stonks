import {
  type ApplicationConfig,
  ErrorHandler,
  Injectable,
  inject,
  isDevMode,
  provideAppInitializer,
  provideBrowserGlobalErrorListeners,
} from '@angular/core';
import { Title } from '@angular/platform-browser';
import { provideServiceWorker } from '@angular/service-worker';
import {
  type RouterStateSnapshot,
  TitleStrategy,
  provideRouter,
  withComponentInputBinding,
  withInMemoryScrolling,
} from '@angular/router';

import { provideApi } from './api/provide-api';
import { routes } from './app.routes';
import { protectRoutes } from './core/auth/auth.guards';
import { ConsoleErrorHandler } from './core/errors/console-error-handler';
import { FirstScreenService } from './core/http/first-screen';
import { TimeZoneService } from './core/format/time-zone.service';
import { LanguageService } from './core/i18n/language.service';
import { t } from './core/i18n/translate';
import { OpenedNoticeService } from './core/notify/opened-notice.service';
import { PrivateTitle } from './core/privacy/private-title';
import { AppUpdateService } from './core/pwa/app-update.service';
import { afterLoadAndIdle } from './core/pwa/sw-registration';
import { TICKER_HELP } from './shared/ticker/instrument-names.service';

/** "Dashboard – Stonks" */
@Injectable({ providedIn: 'root' })
export class StonksTitleStrategy extends TitleStrategy {
  private readonly title = inject(Title);

  override updateTitle(snapshot: RouterStateSnapshot): void {
    const found = this.buildTitle(snapshot);
    const page = found ? t(found) : found;
    this.title.setTitle(page ? `${page} – Stonks` : 'Stonks');
  }
}

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    // Uncaught errors: logged, and one plain toast with Reload (REQ-UX-RESIL-3).
    { provide: ErrorHandler, useExisting: ConsoleErrorHandler },
    provideRouter(
      protectRoutes(routes),
      withComponentInputBinding(),
      withInMemoryScrolling({ scrollPositionRestoration: 'top', anchorScrolling: 'enabled' }),
    ),
    { provide: TitleStrategy, useClass: StonksTitleStrategy },
    // Every tab title hides amounts while Hide money amounts is on.
    { provide: Title, useExisting: PrivateTitle },
    ...provideApi(),
    // Tickers carry their name and a Watch button (REQ-UX-COPY-9, REQ-UX-NAV-10).
    { provide: TICKER_HELP, useValue: true },
    // Opening Today: ask for everything its first screen reads in one call.
    provideAppInitializer(() => inject(FirstScreenService).start()),
    // Apply the stored locale / time zone before the first page renders.
    provideAppInitializer(() => void inject(TimeZoneService)),
    // Apply the console language (Profile) before the first page renders.
    provideAppInitializer(() => inject(LanguageService).ready()),
    // A link from a push, an email or Telegram marks its notification read.
    provideAppInitializer(() => inject(OpenedNoticeService).start()),
    // Caches the app shell and the "assistant-chats" data group (ngsw-config.json).
    // Streams send ngsw-bypass: a data group would hold an endless response
    // until cache.put read all of it. Also the Web Push endpoint for SwPush.
    // Registered after load and idle, so its install never delays a page.
    // Keeps an open console on the deployed version (checks, then reloads at a safe moment).
    provideAppInitializer(() => inject(AppUpdateService).start()),
    // stonks-worker.js is Angular's worker plus the share target for files (CHAT-PHONE-12).
    provideServiceWorker('stonks-worker.js', {
      enabled: !isDevMode(),
      registrationStrategy: () => afterLoadAndIdle(),
    }),
  ],
};
