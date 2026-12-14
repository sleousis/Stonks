import { Injectable, inject } from '@angular/core';

import { t } from '../i18n/translate';
import { TradingDayService } from '../schedule/trading-day.service';
import { OutagesService } from './outages.service';

/**
 * Why prices are old, in one sentence everyone can read (REQ-UX-STATE-2):
 * what the app already knows is down, else only that nothing newer came in.
 * Each fits beside the date on a phone: the status often lands after the
 * figures, and a longer line would push the page down (REQ-UX-PAGE-8).
 */
@Injectable({ providedIn: 'root' })
export class StaleReasonService {
  private readonly outages = inject(OutagesService);
  private readonly day = inject(TradingDayService);

  prices(): string {
    if (this.outages.outages().some((o) => o.key === 'vendor')) {
      return t('The price service is not answering.');
    }
    if (this.day.schedulerStopped()) {
      return t('The scheduler is stopped.');
    }
    if (this.day.missedRun()) {
      return t('The last run did not finish.');
    }
    return t('No newer prices have come in since.');
  }
}
