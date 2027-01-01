import { Injectable } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { unwrap } from './api-call';
import { getWhatsNew, getWhatsNewUnseen, markWhatsNewSeen } from './generated/sdk/whats-new.gen';

/** What changed in Stonks, and which notes this person has seen (kept on the account). */
@Injectable({ providedIn: 'root' })
export class WhatsNewService {
  list() {
    return unwrap(getWhatsNew());
  }

  /** Silent: the dot never raises a toast. */
  async unseen(): Promise<number> {
    return (await unwrap(getWhatsNewUnseen({ headers: SILENT_HEADERS }))).unseen;
  }

  /** Marks the notes that were on screen; answers how many are left. */
  async markSeen(ids: readonly string[]): Promise<number> {
    return (await unwrap(markWhatsNewSeen({ body: { ids: [...ids] }, headers: SILENT_HEADERS })))
      .unseen;
  }
}
