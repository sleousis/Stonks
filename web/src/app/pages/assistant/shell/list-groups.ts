import { COPY } from './copy';
import type { ChatSummary } from './models';
import { t } from '../../../core/i18n/translate';
import { personZone } from '../../../core/format/format';

export interface ChatGroup {
  label: string;
  chats: readonly ChatSummary[];
}

const DAY_MS = 86_400_000;

/** The calendar day number of `epochMs` in `timeZone` (days since 1970 there). */
function dayIn(fmt: Intl.DateTimeFormat, epochMs: number): number {
  const parts = fmt.formatToParts(epochMs);
  const get = (t: string) => Number(parts.find((p) => p.type === t)?.value ?? 0);
  return Math.floor(Date.UTC(get('year'), get('month') - 1, get('day')) / DAY_MS);
}

function formatter(timeZone: string): Intl.DateTimeFormat {
  try {
    return new Intl.DateTimeFormat('en-GB', {
      timeZone,
      year: 'numeric',
      month: 'numeric',
      day: 'numeric',
    });
  } catch {
    return new Intl.DateTimeFormat('en-GB', { year: 'numeric', month: 'numeric', day: 'numeric' });
  }
}

/**
 * Chats by recency (CHAT-LIST-12, C-LIST-1): Pinned first (CHAT-LIST-7),
 * then Today, Yesterday, Previous 7 days and Older in the person's zone.
 * Archived chats leave the list (a search shows them in a group of their own). One pass with a
 * cached formatter, so 1,000 rows stay far under a 50 ms task.
 */
export function groupChats(
  chats: readonly ChatSummary[],
  now: number,
  timeZone = personZone(),
): readonly ChatGroup[] {
  const fmt = formatter(timeZone);
  const today = dayIn(fmt, now);
  const [lToday, lYesterday, lWeek, lOlder] = COPY['C-LIST-1'];
  const lPinned = t('Pinned');
  const buckets = new Map<string, ChatSummary[]>([
    [lPinned, []],
    [lToday, []],
    [lYesterday, []],
    [lWeek, []],
    [lOlder, []],
  ]);
  const sorted = [...chats].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  for (const c of sorted) {
    if (c.archived || c.deletedAt) continue;
    if (c.pinned) {
      buckets.get(lPinned)!.push(c);
      continue;
    }
    const at = Date.parse(c.updatedAt);
    const age = Number.isFinite(at) ? today - dayIn(fmt, at) : Infinity;
    const key = age <= 0 ? lToday : age === 1 ? lYesterday : age <= 7 ? lWeek : lOlder;
    buckets.get(key)!.push(c);
  }
  return [...buckets]
    .filter(([, list]) => list.length > 0)
    .map(([label, list]) => ({ label, chats: list }));
}

function fold(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLocaleLowerCase('en-GB');
}

/** Title filter for the list's search box (CHAT-LIST-1). */
export function filterByTitle(
  chats: readonly ChatSummary[],
  query: string,
): readonly ChatSummary[] {
  const q = fold(query.trim());
  if (!q) return chats;
  return chats.filter((c) => fold(c.title).includes(q));
}
