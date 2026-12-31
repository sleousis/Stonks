import { formatDate } from '../core/format/format';
import { msg, t } from '../core/i18n/translate';
import type { SegmentOption } from './ui/segmented';

/** Plain words for one rule: a short name and what it does. */
export interface RuleWords {
  label: string;
  effect: string;
}

/**
 * The live safeguards and protections, in the order a trading run applies
 * them. The size caps and the price band also act on a paper book.
 */
export const SAFEGUARD_WORDS: Record<string, RuleWords> = {
  capital_ramp: {
    label: msg('Allocation cap'),
    effect: msg('Holdings stay within your allocation and what the account is worth.'),
  },
  live_notional_caps: {
    label: msg('Order size caps'),
    effect: msg('New orders are cut to the largest size allowed per order and per day.'),
  },
  live_share_caps: {
    label: msg('Share count cap'),
    effect: msg('New orders are cut to the largest number of shares allowed per order.'),
  },
  fx_rate: {
    label: msg('Exchange rate'),
    effect: msg(
      'Nothing new is bought in another currency while its exchange rate is missing or old.',
    ),
  },
  price_band: {
    label: msg('Price band'),
    effect: msg(
      'Every order gets a limit price near the last price. A new order is dropped if the price moved too far.',
    ),
  },
  account_rules: {
    label: msg('Account rules'),
    effect: msg('What the account may do where it is held. See the list below.'),
  },
  max_orders_per_run: {
    label: msg('Orders per run'),
    effect: msg('New orders over the limit are dropped. Too many sales stop trading for a check.'),
  },
  stop_cooldown: {
    label: msg('Cool down after a stop'),
    effect: msg(
      'A strategy waits some days before it buys a ticker again after a stop-out. Without protective stops, any losing exit counts.',
    ),
  },
  stop_guard: {
    label: msg('Stop guard'),
    effect: msg(
      'A strategy buys nothing new after too many stop-outs in a short window. Without protective stops, any losing exit counts.',
    ),
  },
  losing_lock: {
    label: msg('Losing streak lock'),
    effect: msg('A ticker whose last trades all lost is locked for a while.'),
  },
  protective_stops: {
    label: msg('Protective stops'),
    effect: msg(
      'Each new position gets a stop order at the broker that stays until the position closes. It sells if the price falls too far, even while Stonks is offline.',
    ),
  },
};

/** The account rules, by the name the account rules engine gives them. */
export const ACCOUNT_RULE_WORDS: Record<string, RuleWords> = {
  restricted: {
    label: msg('Restricted list'),
    effect: msg('Names on your own list, or that the broker refused before, are never bought.'),
  },
  short_permission: {
    label: msg('Short selling allowed'),
    effect: msg('Short sales need a margin account with shorts turned on.'),
  },
  account_known: {
    label: msg('Account read'),
    effect: msg('Nothing new is bought while the account balance cannot be read.'),
  },
  settled_cash: {
    label: msg('Settled cash only'),
    effect: msg(
      'Buys use settled cash only. Sale money waits for settlement (next day in the US, two days in the EU and UK).',
    ),
  },
  buying_power: {
    label: msg('Buying power'),
    effect: msg('Buys fit the funds the broker says are available.'),
  },
  margin_allowed: {
    label: msg('Margin allowed'),
    effect: msg(
      'New positions on margin need margin accounts turned on by your admin and the broker reporting a margin account.',
    ),
  },
  margin_what_if: {
    label: msg('Margin check'),
    effect: msg(
      'The broker prices each new order first. Its margin must leave a safety share of your equity unused.',
    ),
  },
  fx_funding: {
    label: msg('Currency on hand'),
    effect: msg('A buy only spends cash already held in its currency.'),
  },
  pdt: {
    label: msg('Day trading rule'),
    effect: msg(
      'The rule your broker applies to day trades. Until you record it, a margin account under 25,000 USD makes only a few a week.',
    ),
  },
  wash_sale: {
    label: msg('Wash sale'),
    effect: msg('A buy soon after selling the same ticker at a loss is flagged or blocked.'),
  },
  reg_sho: {
    label: msg('Short sale rules'),
    effect: msg('A short sale needs shares to borrow and follows the price test.'),
  },
  priips_kid: {
    label: msg('Fund documents'),
    effect: msg(
      'Retail clients cannot buy a fund without a local key information document. Most US ETFs have none.',
    ),
  },
  short_disclosure: {
    label: msg('Short disclosure'),
    effect: msg('Each short stays under 0.1% of the shares issued.'),
  },
};

/** Plain words for a rule the words above do not know. */
function fallbackWords(name: string): RuleWords {
  const label = name.replace(/_/g, ' ');
  return { label: label.charAt(0).toUpperCase() + label.slice(1), effect: '' };
}

/** The words in the console language (the records hold the English keys). */
function translated(words: RuleWords | undefined): RuleWords | undefined {
  return words && { label: t(words.label), effect: t(words.effect) };
}

export function safeguardWords(name: string): RuleWords {
  return translated(SAFEGUARD_WORDS[name]) ?? fallbackWords(name);
}

export function accountRuleWords(name: string): RuleWords {
  return translated(ACCOUNT_RULE_WORDS[name]) ?? fallbackWords(name);
}

/** The prefix a trading run gives each account rule adjustment. */
const ACCOUNT_RULE_TAG = 'account_rules.';

/**
 * A live rule's risk adjustment in plain words: an account rule
 * (`account_rules.settled_cash`) reads "Account rule: Settled cash only",
 * a live safeguard its own name. Null for any other rule.
 */
export function liveAdjustmentLabel(rule: string): string | null {
  if (rule.startsWith(ACCOUNT_RULE_TAG)) {
    return t('Account rule: {rule}', {
      rule: accountRuleWords(rule.slice(ACCOUNT_RULE_TAG.length)).label,
    });
  }
  const known = SAFEGUARD_WORDS[rule];
  return known ? t(known.label) : null;
}

/** `cy` (Cyprus) is an EU member: the EU account rules apply to it. */
export type Jurisdiction = 'us' | 'eu' | 'uk' | 'cy';
export type AccountType = 'cash' | 'margin';
export type ClientClass = 'retail' | 'professional';

export const JURISDICTION_OPTIONS: SegmentOption<Jurisdiction>[] = [
  { value: 'us', label: 'US' },
  { value: 'eu', label: 'EU' },
  { value: 'uk', label: 'UK' },
  { value: 'cy', label: msg('Cyprus') },
];

/** What a broker may apply to day trades on a margin account. */
export type DayTradingRule = 'pattern_day_trader' | 'intraday_margin' | 'none';

export const DAY_TRADING_RULE_OPTIONS: readonly { value: DayTradingRule | ''; label: string }[] = [
  { value: '', label: msg('Not confirmed yet') },
  { value: 'pattern_day_trader', label: msg('The old 25,000 USD rule') },
  { value: 'intraday_margin', label: msg('The new intraday margin rule') },
  { value: 'none', label: msg('No day trading rule') },
];

/** What each rule means for trading, in one or two sentences. */
export const DAY_TRADING_RULE_HINTS: Readonly<Record<DayTradingRule | '', string>> = {
  '': msg(
    'Ask your broker which one it applies. Until then Stonks keeps to the old, stricter one.',
  ),
  pattern_day_trader: msg(
    'Under 25,000 USD, at most 3 day trades in 5 trading days. US brokers may keep it until 20 October 2027.',
  ),
  intraday_margin: msg(
    'Day trades are not counted. The account must cover its margin all day. It replaced the old rule in the US on 4 June 2026.',
  ),
  none: msg('Your broker told you that no day trading rule applies to this account.'),
};

/** The rule of a profile with the day the broker confirmed it. */
export function dayTradingText(p: {
  day_trading_rule?: DayTradingRule | null;
  day_trading_confirmed_on?: string | null;
}): string {
  const label = DAY_TRADING_RULE_OPTIONS.find((o) => o.value === (p.day_trading_rule ?? ''))!.label;
  return p.day_trading_rule && p.day_trading_confirmed_on
    ? t('{rule}, confirmed on {day}', {
        rule: t(label),
        day: formatDate(p.day_trading_confirmed_on),
      })
    : t(label);
}

export const ACCOUNT_TYPE_OPTIONS: SegmentOption<AccountType>[] = [
  { value: 'cash', label: msg('Cash') },
  { value: 'margin', label: msg('Margin') },
];

export const CLIENT_CLASS_OPTIONS: SegmentOption<ClientClass>[] = [
  { value: 'retail', label: msg('Retail') },
  { value: 'professional', label: msg('Professional') },
];

const OLD_RULE: DayTradingRule = 'pattern_day_trader';

/** What the chosen profile means for trading, one short line each. */
export function profileNotes(p: {
  jurisdiction: Jurisdiction;
  account_type: AccountType;
  client_class: ClientClass;
  day_trading_rule?: DayTradingRule | null;
}): string[] {
  const notes: string[] = [];
  notes.push(
    p.account_type === 'cash'
      ? p.jurisdiction === 'us'
        ? t(
            'Cash account: buys use settled cash only, and sale money settles the next trading day. No short sales.',
          )
        : t(
            'Cash account: buys use settled cash only, and sale money settles two trading days later. No short sales.',
          )
      : t(
          'Margin account: each new order fits the margin the broker works out for it, with a safety share left unused. Short sales need shares the broker can lend.',
        ),
  );
  if (p.jurisdiction === 'us') {
    notes.push(
      t('US rules: wash sales are flagged, and short sales follow the US short sale rules.'),
    );
  } else {
    notes.push(t('EU and UK rules: shorts stay under the disclosure level of 0.1% of shares.'));
    notes.push(
      p.client_class === 'retail'
        ? t('Retail client: funds without a local key information document cannot be bought.')
        : t('Professional client: the fund document rule does not apply.'),
    );
  }
  if (p.account_type === 'margin' && (p.day_trading_rule ?? OLD_RULE) === OLD_RULE) {
    notes.push(t('Under 25,000 USD, only a few day trades a week are allowed.'));
  }
  return notes;
}

/**
 * What a margin account risks, in plain words. Shown before a switch to
 * margin, which needs these acknowledged (roadmap 19.13).
 */
export const MARGIN_RISKS: readonly string[] = [
  msg('The broker lends you money. You can lose more than you put in.'),
  msg('You pay interest on what you borrow, and a fee for every share you short.'),
  msg(
    'If the account falls below its maintenance margin, the broker can sell your positions without asking, at any price.',
  ),
  msg(
    'A short sale has no ceiling on its loss, and the broker can recall the shares you borrowed.',
  ),
  msg(
    'Stonks sells before the broker does when the cushion gets thin, but a fast market can still beat it.',
  ),
];

export type MarginLevel = 'ok' | 'warn' | 'reduce' | 'call';

/** A margin level in plain words, with the tone of its pill. */
export function marginLevelWords(level: MarginLevel | null | undefined): {
  label: string;
  tone: 'positive' | 'warn' | 'negative' | 'neutral';
  effect: string;
} {
  switch (level) {
    case 'ok':
      return {
        label: t('Healthy'),
        tone: 'positive',
        effect: t('Plenty of room above the maintenance margin.'),
      };
    case 'warn':
      return {
        label: t('Thin'),
        tone: 'warn',
        effect: t('The cushion is getting thin. You get an alert. Nothing is sold yet.'),
      };
    case 'reduce':
      return {
        label: t('Reducing'),
        tone: 'negative',
        effect: t(
          'Too thin. The next run sells positions until the cushion is back, before the broker does.',
        ),
      };
    case 'call':
      return {
        label: t('Margin call'),
        tone: 'negative',
        effect: t(
          'Below the maintenance margin. The broker may be selling now. Add cash or close positions.',
        ),
      };
    default:
      return {
        label: t('No margin'),
        tone: 'neutral',
        effect: t('A cash account borrows nothing.'),
      };
  }
}
