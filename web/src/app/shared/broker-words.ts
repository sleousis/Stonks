import { msg, t } from '../core/i18n/translate';

/**
 * Reasons the server keeps as fixed codes in `status_reason`, in the words a
 * person reads (REQ-LEAD-BRK-9).
 */
const LEDGER_WORDS: Readonly<Record<string, string>> = {
  'not found at the broker: the submission never arrived': msg(
    'The order never reached the broker, so nothing was traded.',
  ),
  'cancelled by the kill switch': msg('Cancelled because trading was stopped.'),
};

/** Words of a broker that Stonks has no sentence for (`execution/refusals.py`). */
const QUOTED = msg('The reason given was: "{words}".');
const QUOTED_PATTERN = /^The reason given was: "(.*)"\.$/s;

/**
 * Why a broker refused an order or a connection, in the console language, or
 * null when nothing was said. The server sends one sentence of its own lists
 * (`execution/refusals.py`, `connections/words.py`), whose Greek is in the
 * catalogue. Any other text stays as it is.
 */
export function brokerWords(text: string | null | undefined): string | null {
  const clean = text?.trim();
  if (!clean) return null;
  const quoted = QUOTED_PATTERN.exec(clean);
  if (quoted) return t(QUOTED, { words: quoted[1] });
  return t(LEDGER_WORDS[clean] ?? clean);
}

/** The same with no full stop at the end, for the middle of a sentence. */
export function brokerClause(text: string | null | undefined): string | null {
  return brokerWords(text)?.replace(/\.$/, '') ?? null;
}
