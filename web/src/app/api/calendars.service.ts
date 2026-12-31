import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import {
  chooseCalendarPush,
  createCalendarFeed,
  disconnectCalendarPush,
  getCalendar,
  getCalendarFeed,
  getEarningsWarnings,
  getNews,
  listCalendarPush,
  listEventAlertKinds,
  listPushCalendars,
  revokeCalendarFeed,
  runCalendarPush,
  startCalendarPush,
} from './generated/sdk/calendars.gen';
import type { GetCalendarData, GetNewsData } from './models';

export type CalendarQuery = NonNullable<GetCalendarData['query']>;
export type NewsQuery = NonNullable<GetNewsData['query']>;

/** Earnings, ex-dividend and economic calendars, news, and the ticket's earnings check. */
@Injectable({ providedIn: 'root' })
export class CalendarsService {
  calendar(query: CalendarQuery) {
    return unwrap(getCalendar({ query }));
  }

  news(query: NewsQuery) {
    return unwrap(getNews({ query }));
  }

  /** Silent: the order ticket shows a warning line or nothing, never a toast. */
  earningsWarnings(tickers: readonly string[]) {
    return unwrap(
      getEarningsWarnings({ query: { tickers: tickers.join(',') }, headers: SILENT_HEADERS }),
    );
  }

  /** The upcoming-event alert kinds and how far ahead each looks. */
  alertKinds() {
    return unwrap(listEventAlertKinds({ headers: SILENT_HEADERS }));
  }

  /** Whether your iCalendar feed URL is live (REQ-UNIV-CAL-17). */
  feed() {
    return unwrap(getCalendarFeed());
  }

  /** A new feed URL, shown once; any older one stops working. */
  createFeed() {
    return unwrap(createCalendarFeed());
  }

  revokeFeed() {
    return unwrap(revokeCalendarFeed());
  }

  /** The calendar providers you can push to (REQ-UNIV-CAL-24). */
  pushStatus() {
    return unwrap(listCalendarPush());
  }

  startPush(provider: string) {
    return unwrap(startCalendarPush({ path: { provider } }));
  }

  pushCalendars() {
    return unwrap(listPushCalendars());
  }

  choosePushCalendar(calendarId: string) {
    return unwrap(chooseCalendarPush({ body: { calendar_id: calendarId } }));
  }

  runPush() {
    return unwrap(runCalendarPush());
  }

  disconnectPush() {
    return unwrap(disconnectCalendarPush());
  }
}
