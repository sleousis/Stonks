import { msg, t } from './translate';

/**
 * Sentences the server writes whole, with figures inside, so the catalogue
 * cannot find them by their text (REQ-QUAL-I18N-12). Each is kept here as its
 * pattern. A sentence with no pattern shows as the server wrote it.
 */
const SENTENCES: readonly string[] = [
  msg('More stocks rose than fell: {up} up, {down} down.'),
  msg('More stocks fell than rose: {down} down, {up} up.'),
  msg('Rises and falls were about even: {up} up, {down} down.'),
  msg('{pct} of stocks are above their {days} day average. Most are in uptrends.'),
  msg('{pct} of stocks are above their {days} day average. The market is mixed.'),
  msg('Only {pct} of stocks are above their {days} day average. Most are in downtrends.'),
  msg('{hi} at a one year high and {lo} at a one year low.'),
  msg('{days} on {name} in the last {n} sessions: big sellers are active.'),
  msg('{days} on {name} in the last {n} sessions: some selling pressure.'),
  msg('{days} on {name} in the last {n} sessions: little heavy selling.'),
  msg('{n} distribution day'),
  msg('{n} distribution days'),
  msg('{n} stock'),
  msg('{n} stocks'),
  msg('No price data yet. Update daily prices to see how the market is doing.'),
  msg('US common stocks with recent prices'),
  msg('No signal today.'),
  msg('No lean either way.'),
  msg('Leans long.'),
  msg('Leans short.'),
  msg('Expects {move}, leans long.'),
  msg('Expects {move}, leans short.'),
  msg('Not covered. No ticker matches this holding.'),
  msg('Only trades {classes}, this is {kind}.'),
  msg('No prices yet.'),
  msg('Could not score it ({why}). Try again later.'),
];

interface Pattern {
  readonly text: string;
  readonly names: readonly string[];
  readonly match: RegExp;
}

const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

const PATTERNS: readonly Pattern[] = SENTENCES.filter((s) => s.includes('{')).map((text) => ({
  text,
  names: [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]),
  match: new RegExp(
    `^${text
      .split(/\{\w+\}/)
      .map(escape)
      .join('(.+?)')}$`,
  ),
}));

/** `text` from the server in the console's language, figures kept as they are. */
export function serverText(text: string): string {
  const whole = t(text);
  if (whole !== text) return whole;
  for (const p of PATTERNS) {
    const m = p.match.exec(text);
    if (!m) continue;
    // "3 stocks" inside a longer sentence has its own words.
    const values = p.names.map((name, i) => [name, serverText(m[i + 1])]);
    return t(p.text, Object.fromEntries(values));
  }
  return text;
}
