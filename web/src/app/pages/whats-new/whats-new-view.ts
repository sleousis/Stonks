import type { WhatsNewNoteView } from '../../api/models';
import { type NavItem, type NavViewer, itemForUrl, navItemVisible } from '../../shell/nav-items';

/** The notes of one day, under one heading. */
export interface NewsDay {
  date: string;
  /** "1.0" on the day a release came out, else null: most updates have no number. */
  version: string | null;
  notes: WhatsNewNoteView[];
}

/** "1.0.0" reads "1.0"; a fix release keeps its last number ("1.0.1"). */
export function versionName(version: string): string {
  return version.replace(/^(\d+\.\d+)\.0$/, '$1');
}

/** The notes by day, in the order the server sends them (newest first). */
export function byDay(notes: readonly WhatsNewNoteView[]): NewsDay[] {
  const days: NewsDay[] = [];
  for (const note of notes) {
    let day = days[days.length - 1];
    if (day?.date !== note.date) {
      day = { date: note.date, version: null, notes: [] };
      days.push(day);
    }
    day.notes.push(note);
    if (note.version) day.version = versionName(note.version);
  }
  return days;
}

/** Whole days until at least `atLeast` notes show, so a day is never cut in two. */
export function firstDays(days: readonly NewsDay[], atLeast: number): NewsDay[] {
  const out: NewsDay[] = [];
  let count = 0;
  for (const day of days) {
    if (count >= atLeast) break;
    out.push(day);
    count += day.notes.length;
  }
  return out;
}

/**
 * The menu page a note links to, or null when this person cannot open it
 * (their role, or a feature that is switched off), so no link ends at a
 * closed door.
 */
export function linkedPage(link: string | null | undefined, viewer: NavViewer): NavItem | null {
  if (!link) return null;
  const item = itemForUrl(link);
  return item && navItemVisible(item, viewer) ? item : null;
}
