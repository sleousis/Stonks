import { Injectable } from '@angular/core';

import { unwrap } from './api-call';
import { getAlertTrigger } from './generated/sdk/alerts.gen';

/** What triggered an alert a notification links to (`?alert=price.12`). */
@Injectable({ providedIn: 'root' })
export class AlertTriggersService {
  /** 404 for another person's alert and for a ticker the alert is not about. */
  get(ref: string, ticker?: string) {
    return unwrap(getAlertTrigger({ path: { ref }, query: ticker ? { ticker } : {} }));
  }
}
