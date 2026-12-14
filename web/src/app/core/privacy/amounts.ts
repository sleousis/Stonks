import { MONEY_MASK, moneyHidden } from '../format/format';

const CODES =
  'USD|EUR|GBP|CHF|JPY|CAD|AUD|NZD|SEK|NOK|DKK|PLN|CZK|HUF|HKD|SGD|CNY|INR|ZAR|ILS|TRY|MXN|BRL';
const SIGN = '[$€£¥₹₣]';
const NUMBER = String.raw`[+\-−]?\d(?:[\d,.'\u00a0\u202f]*\d)?(?:\s?[kKmMbB](?![a-zA-Z]))?`;

/** Each way text writes an amount: `before` and `after` are its currency. */
const PATTERNS: readonly RegExp[] = [
  // $1,234.56   +€250.10   US$12
  new RegExp(String.raw`[+\-−]?(?<before>(?:[A-Z]{1,2})?${SIGN}\s?)${NUMBER}`, 'g'),
  // 1.234,56 €
  new RegExp(String.raw`(?<![\w.])${NUMBER}(?<after>\s?${SIGN})`, 'g'),
  // 1,234.56 USD
  new RegExp(String.raw`(?<![\w.])${NUMBER}(?<after>\s?(?:${CODES})\b)`, 'g'),
  // USD 1,234.56
  new RegExp(String.raw`(?<before>\b(?:${CODES})\s?)${NUMBER}`, 'g'),
];

/**
 * Text with every money amount masked and its currency kept: "Bought 10 AAPL
 * for $1,901.00" reads "Bought 10 AAPL for $•••••". Share counts, dates and
 * percentages stay. A number with no currency beside it is left alone.
 */
export function maskAmounts(text: string): string {
  return PATTERNS.reduce(
    (out, pattern) =>
      out.replace(pattern, (...args) => {
        const groups = args.at(-1) as { before?: string; after?: string };
        return `${groups.before ?? ''}${MONEY_MASK}${groups.after ?? ''}`;
      }),
    text,
  );
}

/**
 * `text` as it may show right now: amounts masked while Hide money amounts is
 * on. Reads the switch's signal, so a template or an effect follows it.
 */
export function privateText(text: string): string {
  return moneyHidden() ? maskAmounts(text) : text;
}
