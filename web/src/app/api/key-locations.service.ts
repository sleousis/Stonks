import { Injectable } from '@angular/core';

import { unwrap } from './api-call';
import { confirmKeyLocations, getKeyLocations } from './generated/sdk/key-locations.gen';
import type { ConfirmKeyLocationsRequest } from './models';

/** Where the keys a restore needs are kept (REQ-OPS-ABS-4). A place, never a key. */
@Injectable({ providedIn: 'root' })
export class KeyLocationsService {
  get() {
    return unwrap(getKeyLocations());
  }

  /** Save every place and confirm it is true today (audited). */
  confirm(body: ConfirmKeyLocationsRequest) {
    return unwrap(confirmKeyLocations({ body }));
  }
}
