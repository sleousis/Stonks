import { Injectable } from '@angular/core';

import { unwrap } from './api-call';
import { getTodayMarkets } from './generated/sdk/today.gen';

/** The markets part of Today: moves, exchanges, index charts and headlines. */
@Injectable({ providedIn: 'root' })
export class TodayService {
  markets() {
    return unwrap(getTodayMarkets());
  }
}
