import type { ScreenPresetView } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';

/**
 * The console's words for each preset screen (REQ-UNIV-SCR-21), so they
 * read in Greek too. A preset the console does not know yet shows the
 * API's English.
 */
const WORDS: Readonly<Record<string, { name: string; description: string }>> = {
  value: {
    name: msg('Value'),
    description: msg('Profitable companies priced low against their earnings and book value.'),
  },
  momentum: {
    name: msg('Momentum'),
    description: msg(
      'The strongest risers of the last six months that still trade near their highs.',
    ),
  },
  quality: {
    name: msg('Quality'),
    description: msg('High return on equity, healthy margins and modest debt.'),
  },
  new_highs: {
    name: msg('New 52-week highs'),
    description: msg('Closing at or within 1% of the highest close of the past year.'),
  },
  dividend: {
    name: msg('Dividend income'),
    description: msg('Steady payers with a yield between 3% and 12% that still earn a profit.'),
  },
};

/** A preset's name in the console language. */
export function presetName(p: ScreenPresetView): string {
  return t(WORDS[p.id]?.name ?? p.name);
}

/** What a preset looks for, in the console language. */
export function presetDescription(p: ScreenPresetView): string {
  return t(WORDS[p.id]?.description ?? p.description);
}
