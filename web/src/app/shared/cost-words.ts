import { msg, t } from '../core/i18n/translate';

/** Cost presets and broker fee schedules in words, never their ids (NB-07). */
const WORDS: Readonly<Record<string, string>> = {
  zero: msg('No costs'),
  realistic: msg('Typical'),
  ibkr_tiered: msg('IBKR tiered fees'),
  ibkr_fixed: msg('IBKR fixed fees'),
  crypto_exchange: msg('Crypto exchange fees'),
};

/** A preset or a fee schedule by name. A new one reads as its id in words. */
export function presetWord(name: string): string {
  const word = WORDS[name];
  if (word) return t(word);
  return name.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());
}

/** Market taxes by the server's name (src/stonks/backtest/market_taxes/). */
const TAXES: Readonly<Record<string, string>> = {
  uk_stamp_duty: msg('UK stamp duty'),
  ireland_stamp_duty: msg('Irish stamp duty'),
  france_transaction_tax: msg('French transaction tax'),
  italy_transaction_tax: msg('Italian transaction tax'),
};

/** A market tax in words. One the console does not know keeps the server's label. */
export function taxWord(name: string, label: string): string {
  const word = TAXES[name];
  return word ? t(word) : label;
}
