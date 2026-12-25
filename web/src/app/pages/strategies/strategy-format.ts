import type {
  NotifiedView,
  StatusChangeView,
  StrategyProvenance,
  StrategyStatus,
} from '../../api/models';
import { formatInstantUtc } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { STATUS_WORDS } from '../../shared/governance-labels';
import { periodWords } from '../../shared/strategy-figures';
import type { VerdictLevel } from '../../shared/strategy-verdict';

export { shortClassName, strategyDisplayName, strategyKindName } from '../../shared/strategy-names';

/** Parameter values as compact text: numbers and strings as-is, the rest as JSON. */
export function formatParam(value: unknown): string {
  if (value === null || value === undefined) return '–';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return JSON.stringify(value);
}

/** The list filters, in the trader's lifecycle words (UX-09). */
export const STATUS_FILTERS: readonly { value: StrategyStatus | null; label: string }[] = [
  { value: null, label: msg('All') },
  { value: 'active', label: STATUS_WORDS.active },
  { value: 'shadow', label: STATUS_WORDS.shadow },
  { value: 'retired', label: STATUS_WORDS.retired },
];

export function asStatus(value: string | null | undefined): StrategyStatus | null {
  return value === 'active' || value === 'shadow' || value === 'retired' ? value : null;
}

/**
 * The callout tone of a verdict, so the same verdict looks the same on the
 * strategy page and the tear sheet: a warning band for promising, an error
 * band for not good enough yet, and a plain callout otherwise.
 */
export function verdictTone(level: VerdictLevel): 'gain' | 'warn' | 'loss' | 'info' {
  if (level === 'worth') return 'gain';
  if (level === 'not_yet') return 'loss';
  return 'info';
}

/** Who changed a status, as people read it: the system is "Stonks" (F31). */
export function actorName(actor: string): string {
  if (actor === 'service:cli') return t('An admin on the server');
  if (!actor || /^(service|system)(:|$)/i.test(actor)) return 'Stonks';
  // An account that is gone has no name left, only its id.
  if (/^user:usr_/i.test(actor)) return t('A closed account');
  return actor.replace(/^user:/i, '');
}

/** The name behind one status change (REQ-STRAT-AUD-3). */
export function changeActor(h: Pick<StatusChangeView, 'actor' | 'actor_name'>): string {
  return h.actor_name || actorName(h.actor);
}

/** The instant in UTC, for the hover text of a local time. */
export function utcTime(value: string): string {
  return t('{time} UTC', { time: formatInstantUtc(value) });
}

/** What the robustness tests ran on: "Backtest, Jan 2, 2020 to Dec 31, 2024" (REQ-UX-DATA-5). */
export function testedOver(p: StrategyProvenance | null | undefined): string {
  const period = periodWords(p?.tested_from, p?.tested_to);
  return period ? `${t('Backtest')}, ${period}` : t('Backtest, on past prices');
}

/** Makers that name a source, not a person (REQ-STRAT-REG-16). */
const CREATOR_SOURCES: ReadonlySet<string> = new Set(['lab', 'studio', 'starter', 'system']);

/**
 * Another person made it: its name and notes are their words, untrusted text
 * the page marks "Built by another member" (REQ-STRAT-SEC-10).
 */
export function builtByAnotherMember(
  createdBy: string | null | undefined,
  me: string | null | undefined,
): boolean {
  return !!createdBy && !CREATOR_SOURCES.has(createdBy) && createdBy !== me;
}

/** Who a status change told, after its toast (REQ-STRAT-STATE-9). */
export function notifiedWords(n: Pick<NotifiedView, 'people' | 'you'> | null | undefined): string {
  if (!n) return '';
  const people = n.people ?? 0;
  if (people === 0) return t('Nobody else was told.');
  if (n.you && people === 1) return t('Stonks told you, as the owner of a follow it changed.');
  if (n.you) return t('Stonks told {n} people who follow it, you among them.', { n: people });
  return people === 1
    ? t('Stonks told 1 person who follows it.')
    : t('Stonks told {n} people who follow it.', { n: people });
}
