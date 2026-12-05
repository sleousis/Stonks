/**
 * The currencies a portfolio's figures, an allocation or an imported
 * statement can be in, picked from a list instead of typed (F80, F140).
 * A stored code outside the list is kept as a choice (`currencyChoices`).
 */
export const CURRENCIES: readonly { code: string; name: string }[] = [
  { code: 'USD', name: 'US dollar' },
  { code: 'EUR', name: 'Euro' },
  { code: 'GBP', name: 'British pound' },
  { code: 'CHF', name: 'Swiss franc' },
  { code: 'JPY', name: 'Japanese yen' },
  { code: 'CAD', name: 'Canadian dollar' },
  { code: 'AUD', name: 'Australian dollar' },
  { code: 'SEK', name: 'Swedish krona' },
  { code: 'NOK', name: 'Norwegian krone' },
  { code: 'DKK', name: 'Danish krone' },
  { code: 'HKD', name: 'Hong Kong dollar' },
  { code: 'SGD', name: 'Singapore dollar' },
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
