import { Injectable } from '@angular/core';

import { unwrap } from './api-call';
import { getControlsReview, signOffControlsReview } from './generated/sdk/controls-review.gen';
import type { SignOffRequest } from './models';

/** The quarterly controls review (PORT8): admins read the checklist and sign it off. */
@Injectable({ providedIn: 'root' })
export class ControlsReviewService {
  /** This quarter's checklist, or `quarter` (e.g. 2026-Q4). */
  get(quarter?: string) {
    return unwrap(getControlsReview({ query: quarter ? { quarter } : {} }));
  }

  /** Record the review as done (audited). Nothing blocks while it waits. */
  signOff(body: SignOffRequest) {
    return unwrap(signOffControlsReview({ body }));
  }
}
