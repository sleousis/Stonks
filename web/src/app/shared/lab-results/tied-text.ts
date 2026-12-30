import { formatNumber } from '../../core/format/format';
import { t } from '../../core/i18n/translate';

/**
 * One sentence for a result whose buckets hold names with the same value,
 * or `null` when every bucket had values of its own.
 */
export function tiedText(r: { tied_dates?: number; n_dates: number }): string | null {
  if (!r.tied_dates) return null;
  return t(
    'On {n} of {total} dates there were too few different values to fill every bucket. Names with the same value are shared evenly between buckets, so read the gaps between buckets with care.',
    {
      n: formatNumber(r.tied_dates, { digits: 0 }),
      total: formatNumber(r.n_dates, { digits: 0 }),
    },
  );
}
