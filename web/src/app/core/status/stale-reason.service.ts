import { Injectable, inject } from '@angular/core';

import { t } from '../i18n/translate';
import { TradingDayService } from '../schedule/trading-day.service';
import { OutagesService } from './outages.service';

/**
 * Why prices are old, in one sentence everyone can read (REQ-UX-STATE-2):
 * what the app already knows is down, else only that nothing newer came in.
 */
@Injectable({ providedIn: 'root' })
export class StaleReasonService {
  private readonly outages = inject(OutagesService);
  private readonly day = inject(TradingDayService);

  prices(): string {
    if (this.outages.outages().some((o) => o.key === 'vendor')) {
      return t('The price service is not answering, so no newer prices have come in.');
    }
    if (this.day.schedulerStopped()) {
      return t('The scheduler is stopped, so nothing updates until an admin restarts it.');
    }
    if (this.day.missedRun()) {
      return t('The last trading run did not finish, so these figures are from an earlier one.');
    }
    return t('No newer prices have come in since.');
  }
}
