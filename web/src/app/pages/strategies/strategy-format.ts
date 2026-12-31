import type {
  NotifiedView,
  StatusChangeView,
  StrategyMetadataView,
  StrategyProvenance,
  StrategyStatus,
} from '../../api/models';
import { formatInstantUtc, formatMoney } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { STATUS_WORDS } from '../../shared/governance-labels';
import { rankingParam } from '../../shared/ranking-param';
import { periodWords } from '../../shared/strategy-figures';
import type { VerdictLevel } from '../../shared/strategy-verdict';
import { assetClassWords } from '../lab/lab-requests';

export { shortClassName, strategyDisplayName, strategyKindName } from '../../shared/strategy-names';

/** The family of an idea, in words. */
export const ALPHA_FAMILY_LABELS: Record<StrategyMetadataView['alpha_family'], string> = {
  trend: msg('Trend'),
  reversion: msg('Mean reversion'),
  carry: msg('Carry'),
  value: msg('Value'),
  quality: msg('Quality'),
  growth: msg('Growth'),
  sentiment: msg('Sentiment'),
  data_driven: msg('Data-driven'),
  benchmark: msg('Benchmark'),
  other: msg('Other'),
};

/** Parameter values as compact text: a held ranking by its name, numbers and strings as-is, the rest as JSON. */
export function formatParam(value: unknown): string {
  if (value === null || value === undefined) return '–';
  const ranking = rankingParam(value);
  if (ranking) return ranking;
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

/** One line of a strategy's Known limits list. */
export interface KnownLimit {
  label: string;
  text: string;
  /** A measured figure, set in the mono face (the Mono Figure Rule). */
  figure: boolean;
}

/** The parts of a strategy card the Known limits list reads. */
export interface LimitsCard {
  applicable_asset_classes: readonly string[];
  metadata: { label_horizon_bars: number };
  provenance?: { premortem?: string | null } | null;
}

/** The parts of the approval checklist the Known limits list reads. */
export interface LimitsChecklist {
  premortem?: string | null;
  min_capital?: number | null;
  currency?: string | null;
}

/**
 * What a strategy is not built for (REQ-STRAT-INV-5, SR 11-7 model
 * limitations): the asset classes it trades, how long it holds, where its
 * author said it fails, and the smallest book it needs. A line is left out
 * when nothing is recorded, so an empty list means No limits recorded.
 */
export function knownLimits(
  card: LimitsCard | null | undefined,
  checklist: LimitsChecklist | null | undefined,
): KnownLimit[] {
  const rows: KnownLimit[] = [];
  const classes = card?.applicable_asset_classes ?? [];
  if (classes.length)
    rows.push({ label: t('Trades only'), text: assetClassWords(classes), figure: false });
  const horizon = card?.metadata.label_horizon_bars ?? 0;
  if (horizon > 0) {
    rows.push({
      label: t('Holds for'),
      text: horizon === 1 ? t('1 period') : t('{n} periods', { n: horizon }),
      figure: true,
    });
  }
  const premortem = card?.provenance?.premortem?.trim() || checklist?.premortem?.trim() || '';
  if (premortem) rows.push({ label: t('Where it can fail'), text: premortem, figure: false });
  const capital = checklist?.min_capital;
  if (typeof capital === 'number' && Number.isFinite(capital) && capital > 0) {
    rows.push({
      label: t('Needs at least'),
      text: formatMoney(capital, { currency: checklist?.currency ?? null }),
      figure: true,
    });
  }
  return rows;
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
