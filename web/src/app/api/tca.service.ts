import { Injectable, inject } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { PortfolioContextService } from '../core/portfolio/portfolio-context.service';

import { unwrap } from './api-call';
import {
  addJournalNote,
  getExecutionQuality,
  getOrderTca,
  getTcaSummary,
  listJournal,
  listJournalNoteHistory,
  updateJournalNote,
} from './generated/sdk/tca.gen';
import type { GetTcaSummaryData, ListJournalData } from './models';

/** Trade costs (implementation shortfall) and the trade journal, for the picked portfolio. */
@Injectable({ providedIn: 'root' })
export class TcaService {
  private readonly ctx = inject(PortfolioContextService);

  summary(query?: GetTcaSummaryData['query']) {
    return unwrap(getTcaSummary({ query: { ...this.ctx.query(), ...query } }));
  }

  /** One month ("2026-03") of the picked portfolio's orders by order type. */
  quality(month: string) {
    return unwrap(getExecutionQuality({ query: { ...this.ctx.query(), month } }));
  }

  journal(query?: ListJournalData['query']) {
    return unwrap(listJournal({ query: { ...this.ctx.query(), ...query } }));
  }

  order(clientId: string) {
    return unwrap(getOrderTca({ path: { client_id: clientId } }));
  }

  // The writes are silent: the page shows the message itself (REQ-BOOKS-ST-5).
  addNote(clientId: string, note: string) {
    return unwrap(
      addJournalNote({ path: { client_id: clientId }, body: { note }, headers: SILENT_HEADERS }),
    );
  }

  editNote(noteId: number, note: string) {
    return unwrap(
      updateJournalNote({ path: { note_id: noteId }, body: { note }, headers: SILENT_HEADERS }),
    );
  }

  /** Every saved text of a note, newest first. */
  noteHistory(noteId: number) {
    return unwrap(
      listJournalNoteHistory({ path: { note_id: noteId }, query: { limit: 500 } }),
    ).then((page) => page.items);
  }
}
