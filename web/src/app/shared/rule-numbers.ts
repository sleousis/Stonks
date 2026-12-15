import { formatNumber } from '../core/format/format';
import { t } from '../core/i18n/translate';

/** What a rule's adjustment carries about its limit, from any endpoint. */
export interface RuleNumbers {
  limit?: number | null;
  observed?: number | null;
  original_quantity?: number | null;
  adjusted_quantity?: number | null;
}

/**
 * "Limit 0.1, measured 0.15": the limit a rule enforced and what it saw
 * (REQ-EXEC-SAFE-15). Null when the rule has no number of its own: then its
 * limit is the quantity it left, which the line beside it already says.
 */
export function ruleNumbersText(a: RuleNumbers): string | null {
  if (typeof a.limit !== 'number' || typeof a.observed !== 'number') return null;
  if (a.limit === a.adjusted_quantity && a.observed === a.original_quantity) return null;
  return t('Limit {limit}, measured {observed}', {
    limit: plain(a.limit),
    observed: plain(a.observed),
  });
}

/** Small ratios keep four decimals, everything else reads as usual. */
function plain(value: number): string {
  return formatNumber(value, Math.abs(value) < 1 ? { digits: 4 } : {});
}
