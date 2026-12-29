import { Injectable, computed, inject, signal } from '@angular/core';

import { SessionService } from '../../core/auth/session.service';
import { AppUpdateService } from '../../core/pwa/app-update.service';

/** A day note as typed: the plan before the session and the review after it. */
export interface DayNoteText {
  plan: string;
  review: string;
}

/**
 * Day notes typed and not saved yet, one per person, portfolio and day, so
 * looking at another day, portfolio or trade never loses them and a save
 * never puts one day's text on another. In memory only: a note is private,
 * so nothing of it stays in the browser. While any waits, a new version of
 * the console never reloads over it.
 */
@Injectable({ providedIn: 'root' })
export class DayNoteDrafts {
  private readonly session = inject(SessionService);
  private readonly kept = signal<ReadonlyMap<string, DayNoteText>>(new Map());

  constructor() {
    inject(AppUpdateService).holdWhile(computed(() => this.kept().size > 0));
  }

  /** The unsaved text of `day` in portfolio `book`, or null when nothing waits. */
  get(book: string, day: string): DayNoteText | null {
    return this.kept().get(this.prefix(book) + day) ?? null;
  }

  /** Keep `text` for `day`, or forget it when it is what `stored` already holds. */
  keep(book: string, day: string, text: DayNoteText, stored: DayNoteText): void {
    const same = text.plan === stored.plan && text.review === stored.review;
    this.kept.update((old) => {
      const next = new Map(old);
      if (same) next.delete(this.prefix(book) + day);
      else next.set(this.prefix(book) + day, text);
      return next;
    });
  }

  /** The days of portfolio `book` with unsaved text, oldest first. */
  days(book: string): string[] {
    const prefix = this.prefix(book);
    return [...this.kept().keys()]
      .filter((key) => key.startsWith(prefix))
      .map((key) => key.slice(prefix.length))
      .sort();
  }

  private prefix(book: string): string {
    return `${this.session.me()?.user_id ?? ''}|${book}|`;
  }
}
