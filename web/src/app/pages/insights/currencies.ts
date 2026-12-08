import { msg } from '../../core/i18n/translate';
/**
 * The currencies a portfolio's figures, an allocation or an imported
 * statement can be in, picked from a list instead of typed (F80, F140).
 * A stored code outside the list is kept as a choice (`currencyChoices`).
 */
export const CURRENCIES: readonly { code: string; name: string }[] = [
  { code: 'USD', name: msg('US dollar') },
  { code: 'EUR', name: msg('Euro') },
  { code: 'GBP', name: msg('British pound') },
  { code: 'CHF', name: msg('Swiss franc') },
  { code: 'JPY', name: msg('Japanese yen') },
  { code: 'CAD', name: msg('Canadian dollar') },
  { code: 'AUD', name: msg('Australian dollar') },
  { code: 'SEK', name: msg('Swedish krona') },
  { code: 'NOK', name: msg('Norwegian krone') },
  { code: 'DKK', name: msg('Danish krone') },
  { code: 'HKD', name: msg('Hong Kong dollar') },
  { code: 'SGD', name: msg('Singapore dollar') },
];

/** The list, plus `current` when a stored value is not in it, so it never vanishes. */
export function currencyChoices(
  current: string | null | undefined,
): { code: string; name: string }[] {
  const code = (current ?? '').trim().toUpperCase();
  return !code || CURRENCIES.some((c) => c.code === code)
    ? [...CURRENCIES]
    : [...CURRENCIES, { code, name: code }];
}
