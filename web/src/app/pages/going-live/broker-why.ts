import { msg, t } from '../../core/i18n/translate';

/**
 * Why the server could not read the broker (`read_error` of
 * `GET /live/margin` and `/live/capabilities`): its own fixed sentences,
 * listed for the translation. A broker's own message is shown as it wrote it.
 */
export const BROKER_REASONS: readonly string[] = [
  msg('this portfolio is not linked to a broker account'),
  msg('the portfolio has no broker'),
  msg('the broker does not report its account'),
  msg('the broker did not answer'),
];

/** The broker's silence, as an order preview says it: nothing is sent by a read. */
const SILENT = /^the broker did not answer\b/i;

/** The reason in the reader's language, with no full stop, to stand in a sentence. */
export function brokerWhy(raw: string | null | undefined): string {
  if (!raw) return t('no broker linked');
  if (SILENT.test(raw)) return t('the broker did not answer');
  return t(raw.trim().replace(/\.$/, ''));
}
