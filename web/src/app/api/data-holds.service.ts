import { Injectable } from '@angular/core';

import { unwrap } from './api-call';
import { getDataHolds } from './generated/sdk/data-rules.gen';

/** The halt and the buys our data holds back, for the reader's portfolios. */
@Injectable({ providedIn: 'root' })
export class DataHoldsService {
  get() {
    return unwrap(getDataHolds());
  }
}
