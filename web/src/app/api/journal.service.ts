import { Injectable, inject } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { PortfolioContextService } from '../core/portfolio/portfolio-context.service';

import { unwrap } from './api-call';
import {
  addJournalTradeImage,
  createPlaybook,
  deleteJournalImage,
  deleteJournalNote,
  getJournalBreakdown,
  getJournalImage,
  getJournalTrade,
  getPnlCalendar,
  listCostlyMistakes,
  listJournalDayNotes,
  listJournalLabels,
  listJournalNotes,
  listJournalReviewHistory,
  listJournalTradeImages,
  listJournalTrades,
  listOrphanedJournalReviews,
  listPlaybooks,
  reviewJournalTrade,
  saveJournalDayNote,
  updatePlaybook,
} from './generated/sdk.gen';
import type {
  AnnotationRequest,
  DayNoteRequest,
  GetJournalBreakdownData,
  GetPnlCalendarData,
  ListJournalNotesData,
  ListJournalTradesData,
  PlaybookCreate,
  PlaybookUpdate,
} from './models';

/** Image routes answer raw bytes. */
const AS_BLOB = { responseType: 'blob' } as object;

/** The round-trip journal (roadmap 23.3), for the picked portfolio. */
@Injectable({ providedIn: 'root' })
export class JournalService {
  private readonly ctx = inject(PortfolioContextService);

  trades(query?: ListJournalTradesData['query']) {
    return unwrap(listJournalTrades({ query: { ...this.ctx.query(), ...query } }));
  }

  trade(tradeId: number) {
    return unwrap(getJournalTrade({ path: { trade_id: tradeId }, query: this.ctx.query() }));
  }

  // The writes are silent: the form shows the message itself (REQ-BOOKS-ST-5).
  review(tradeId: number, body: AnnotationRequest) {
    return unwrap(
      reviewJournalTrade({
        path: { trade_id: tradeId },
        query: this.ctx.query(),
        body,
        headers: SILENT_HEADERS,
      }),
    );
  }

  calendar(query?: GetPnlCalendarData['query']) {
    return unwrap(getPnlCalendar({ query: { ...this.ctx.query(), ...query } }));
  }

  breakdown(query?: GetJournalBreakdownData['query']) {
    return unwrap(getJournalBreakdown({ query: { ...this.ctx.query(), ...query } }));
  }

  /** Mistakes that cost money in 3 or more trades of the last 30 days. */
  costlyMistakes() {
    return unwrap(listCostlyMistakes({ query: this.ctx.query(), headers: SILENT_HEADERS }));
  }

  /** Your daily notes (plan before, review after), oldest first. */
  dayNotes(since?: string, until?: string) {
    return unwrap(
      listJournalDayNotes({
        query: { ...this.ctx.query(), since: since ?? null, until: until ?? null },
      }),
    );
  }

  /** Replace one day's note; both empty remove it (the answer is null). */
  saveDayNote(day: string, body: DayNoteRequest) {
    return unwrap(
      saveJournalDayNote({ path: { day }, query: this.ctx.query(), body, headers: SILENT_HEADERS }),
    );
  }

  images(tradeId: number) {
    return unwrap(listJournalTradeImages({ path: { trade_id: tradeId }, query: this.ctx.query() }));
  }

  /** Keep a screenshot (base64 PNG or JPEG, at most 5 MB) with the review. */
  addImage(tradeId: number, data: string) {
    return unwrap(
      addJournalTradeImage({
        path: { trade_id: tradeId },
        query: this.ctx.query(),
        body: { data },
        headers: SILENT_HEADERS,
      }),
    );
  }

  /** One screenshot's bytes, for an object URL (the API needs the session). */
  imageBlob(imageId: string): Promise<Blob> {
    return unwrap(
      getJournalImage({ path: { image_id: imageId }, query: this.ctx.query(), ...AS_BLOB }),
    ) as Promise<Blob>;
  }

  deleteImage(imageId: string) {
    return unwrap(
      deleteJournalImage({
        path: { image_id: imageId },
        query: this.ctx.query(),
        headers: SILENT_HEADERS,
      }),
    );
  }

  /** Every saved version of a trade's review, newest first (REQ-BOOKS-JRN-22). */
  reviewHistory(tradeId: number) {
    return unwrap(
      listJournalReviewHistory({
        path: { trade_id: tradeId },
        query: { ...this.ctx.query(), limit: 500 },
      }),
    ).then((page) => page.items);
  }

  labels() {
    return unwrap(listJournalLabels({ query: this.ctx.query() }));
  }

  /** Reviews whose trade is gone (an import undo), newest first (REQ-BOOKS-JRN-24). */
  orphanedReviews() {
    return unwrap(listOrphanedJournalReviews({ query: { ...this.ctx.query(), limit: 500 } })).then(
      (page) => page.items,
    );
  }

  playbooks(includeArchived = false) {
    return unwrap(listPlaybooks({ query: { include_archived: includeArchived, limit: 500 } })).then(
      (page) => page.items,
    );
  }

  /** Your newest notes on tickers and playbooks, newest first (CHAT-MSG-10). */
  notes(query?: ListJournalNotesData['query']) {
    return unwrap(listJournalNotes({ query: { limit: 500, ...query } })).then((page) => page.items);
  }

  deleteNote(noteId: string) {
    return unwrap(deleteJournalNote({ path: { note_id: noteId }, headers: SILENT_HEADERS }));
  }

  createPlaybook(body: PlaybookCreate) {
    return unwrap(createPlaybook({ body, headers: SILENT_HEADERS }));
  }

  updatePlaybook(id: string, body: PlaybookUpdate) {
    return unwrap(updatePlaybook({ path: { playbook_id: id }, body, headers: SILENT_HEADERS }));
  }
}
