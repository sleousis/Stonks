import { Injectable, computed, inject } from '@angular/core';

import { SessionService } from '../../core/auth/session.service';
import { msg } from '../../core/i18n/translate';

/**
 * What to do about missing data, by who reads it (REQ-DATA-SURF-11). Only
 * an admin can load data, so nobody else is told to use Update data. Each
 * text is a message key: translate it where it shows.
 */
@Injectable({ providedIn: 'root' })
export class EmptyDataHints {
  private readonly session = inject(SessionService);
  /** May load data (POST /api/ingest/runs). */
  readonly canLoad = computed(() => this.session.can('operations.run'));

  /** The one step on a fresh install. */
  readonly firstLoad = computed(() =>
    this.canLoad()
      ? msg('Add a data key on the server, then load prices with Update data on the Data page.')
      : msg('Ask an admin to load prices. They show here as soon as they are stored.'),
  );
  /** One ticker, or one range of it, has no prices. */
  readonly noPrices = computed(() =>
    this.canLoad()
      ? msg("Widen the dates, choose another interval, or update this ticker's data below.")
      : msg(
          "Widen the dates, choose another interval, or ask an admin to update this ticker's data.",
        ),
  );
  readonly noUpdates = computed(() =>
    this.canLoad()
      ? msg('Updates run on the daily schedule, or start one with Update data.')
      : msg('Updates run on the daily schedule, or an admin starts one.'),
  );
}
