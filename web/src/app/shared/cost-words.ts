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
