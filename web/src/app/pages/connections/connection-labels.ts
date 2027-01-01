import type { ConnectionView, ProviderView, SyncResultView } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';

/** What each read capability gives, in a trader's words. */
const CAPABILITY_WORDS: Record<string, string> = {
  read_positions: msg('positions'),
  read_balances: msg('cash'),
  read_activity: msg('activity'),
  read_orders: msg('orders'),
};

/** "Reads positions, cash and activity." from the provider's capabilities. */
export function providerGives(provider: ProviderView): string {
  // In a fixed order, whatever order the server lists them in.
  const words = Object.entries(CAPABILITY_WORDS)
    .filter(([capability]) => provider.capabilities.includes(capability))
    .map(([, word]) => t(word));
  if (words.length === 0) return t('Reads your account.');
  return t('Reads {what}.', { what: joinWords(words) });
}

/**
 * Why a broker that could trade only reads here (REQ-LEAD-BRK-5, -7). The
 * server sends one of these sentences; each is marked so it has Greek.
 */
export const READ_ONLY_REASONS: readonly string[] = [
  msg('Stonks has no broker checks for this route yet, so it only reads.'),
  msg(
    'This route changed since it last passed the broker checks, so it only reads until it passes them again.',
  ),
  msg(
    "Trading 212's API terms (sections 4.2(a), 6.2 and 6.3) forbid automated trading, so Stonks never places orders there on its own until Trading 212 agrees in writing.",
  ),
];

/**
 * Whether Stonks ever places orders through this broker (F53): a provider
 * that can trade places orders only when you allow it, one that cannot
 * only reads. A broker that could trade but has not passed the broker
 * checks, or whose terms forbid it, says why (REQ-LEAD-BRK-5).
 */
export function providerReach(
  provider: Pick<ProviderView, 'can_trade'> & Partial<Pick<ProviderView, 'read_only_reason'>>,
): string {
  if (provider.can_trade) return t('Reads, and places orders when you allow it.');
  if (provider.read_only_reason) {
    return `${t('Reads only for now.')} ${t(provider.read_only_reason)}`;
  }
  return t('Reads only. It never places an order there.');
}

/** How the trader connects: typing keys here, or signing in on the provider's site. */
export function providerFlow(provider: ProviderView): string {
  if (provider.needs_gateway) {
    return t('Runs through an IB Gateway on the server. Pick the gateway your admin set up.');
  }
  return provider.auth_flow === 'portal'
    ? t('You sign in on the {broker} site. Stonks never sees your password.', {
        broker: provider.display_name,
      })
    : t('You paste API keys from your {broker} account.', { broker: provider.display_name });
}

/** Where to find the keys, for providers where that is not obvious. */
export const KEY_HINTS: Record<string, string> = {
  etoro: msg(
    'In eToro open Settings, then Trading, then API keys. Create a key pair for your demo or real account.',
  ),
};

/** Brokers with a paper endpoint take an extra `paper` field (Alpaca). */
export function offersPaper(provider: ProviderView): boolean {
  return provider.has_paper;
}

const FIELD_WORDS: Record<string, string> = {
  gateway: msg('Gateway'),
  api_key: msg('API key'),
  secret_key: msg('Secret key'),
  private_key: msg('Private key'),
  api_secret: msg('API secret'),
  token: msg('Token'),
};

/** `secret_key` -> "Secret key". */
export function fieldLabel(field: string): string {
  if (FIELD_WORDS[field]) return t(FIELD_WORDS[field]);
  const words = field.replace(/[_-]+/g, ' ').trim().toLowerCase();
  const text = words.replace(/\bapi\b/g, 'API').replace(/\bid\b/g, 'ID');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** The field name inside a sentence: "secret key", but "API key" keeps its capitals. */
export function fieldNoun(field: string): string {
  const label = fieldLabel(field);
  return /^[A-Z][a-z]/.test(label) ? label.charAt(0).toLowerCase() + label.slice(1) : label;
}

/** The CSV statements connection (23.17) is not a provider: name it here. */
export const CSV_PROVIDER = 'csv';

export const CONNECTION_STATUS_LABEL: Record<ConnectionView['status'], string> = {
  pending: msg('Waiting to finish'),
  active: msg('Connected'),
  error: msg('Needs attention'),
};

export const SYNC_STATUS_LABEL: Record<SyncResultView['status'], string> = {
  ok: msg('Synced'),
  partial: msg('Partly synced'),
  error: msg('Sync failed'),
};

/**
 * Test providers (`fake`, `fake_portal`, `fake_trading`) only exist when an
 * admin turns them on for development. They keep working, but say what
 * they are, so a real console never shows a "Fake broker" (F142).
 */
export function isTestProvider(name: string): boolean {
  return name === 'fake' || name.startsWith('fake_');
}

const TEST_NAMES: Record<string, string> = {
  fake: msg('Test broker (development only)'),
  fake_portal: msg('Test aggregator (development only)'),
  fake_trading: msg('Test trading broker (development only)'),
};

/** The providers with test ones named as such. */
export function withTestLabels<P extends { name: string; display_name: string }>(
  providers: readonly P[],
): P[] {
  return providers.map((p) =>
    isTestProvider(p.name)
      ? { ...p, display_name: t(TEST_NAMES[p.name] ?? msg('Test provider (development only)')) }
      : p,
  );
}

/** The provider's display name, or its short name when the list is not loaded. */
export function providerName(providers: readonly ProviderView[] | undefined, name: string): string {
  if (name === CSV_PROVIDER) return t('CSV imports');
  return providers?.find((p) => p.name === name)?.display_name ?? name;
}

/** "Alpaca, IBKR and SnapTrade". */
export function joinNames(names: readonly string[]): string {
  return joinWords(names);
}

function joinWords(words: readonly string[]): string {
  if (words.length === 1) return words[0];
  return t('{list} and {last}', {
    list: words.slice(0, -1).join(', '),
    last: words[words.length - 1],
  });
}
