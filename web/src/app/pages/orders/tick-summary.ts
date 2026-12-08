import type { TickSummary } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import { strategyDisplayName } from '../../shared/strategy-names';

export interface TickOutcome {
  kind: 'winner' | 'exit' | 'error' | 'none';
  /** One line for tables and cards. */
  text: string;
  strategyId: string | null;
  /** The strategy's display name (never the raw id), or null. */
  strategyName: string | null;
}

/**
 * What a tick decided, from its summary: the winning strategy, or the
 * strategy whose positions it exited when no candidate qualified.
 */
export function tickOutcome(summary: TickSummary | null | undefined): TickOutcome {
  if (!summary) return { kind: 'none', text: '–', strategyId: null, strategyName: null };
  if (summary.error) {
    return {
      kind: 'error',
      text: summary.error_type ?? t('Error'),
      strategyId: null,
      strategyName: null,
    };
  }
  const winner = summary.winner_strategy_id;
  if (winner) {
    const name = strategyDisplayName(winner, { name: summary.winner_strategy_name });
    return { kind: 'winner', text: name, strategyId: winner, strategyName: name };
  }
  const exit = summary.exit_strategy_id;
  if (exit) {
    const name = strategyDisplayName(exit, { name: summary.exit_strategy_name });
    return { kind: 'exit', text: t('Exit {name}', { name }), strategyId: exit, strategyName: name };
  }
  return {
    kind: 'none',
    text: summary.reason ? humanize(summary.reason) : t('No winner'),
    strategyId: null,
    strategyName: null,
  };
}

/** "no_candidates" → "No candidates". */
export function humanize(value: string): string {
  const text = value.replace(/_/g, ' ').trim();
  return text ? text[0].toUpperCase() + text.slice(1) : text;
}

/** Stale buys dropped / open-order conflicts, when the summary reports them. */
export function tickNotes(summary: TickSummary | null | undefined): string[] {
  if (!summary) return [];
  const notes: string[] = [];
  const stale = summary.stale_buys_dropped ?? [];
  if (stale.length) {
    notes.push(t('Dropped buys on stale prices: {tickers}.', { tickers: stale.join(', ') }));
  }
  const conflicts = summary['open_order_conflicts'];
  if (Array.isArray(conflicts) && conflicts.length) {
    notes.push(
      t('Skipped tickers with open orders at the broker: {tickers}.', {
        tickers: conflicts.join(', '),
      }),
    );
  }
  return notes;
}

/** One word per run state, as docs/design/vocabulary.md says (M5). */
export const TICK_STATUSES = [
  { value: 'ok', label: msg('Done') },
  { value: 'partial', label: msg('Partly done') },
  { value: 'error', label: msg('Failed') },
  { value: 'running', label: msg('Running') },
] as const;

/** The run state as one word ("ok" reads "Done"); an unknown state shows as is. */
export function tickStatusLabel(status: string): string {
  const known = TICK_STATUSES.find((s) => s.value === status);
  return known ? t(known.label) : status;
}
