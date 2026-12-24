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

/** The tickers of a summary's list: plain names, or rows that name one. */
function tickersOf(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const names = value.map((v) => (typeof v === 'string' ? v : String(v?.ticker ?? '')));
  return [...new Set(names.filter(Boolean))];
}

/** What a run left out and why, when the summary reports it. */
export function tickNotes(summary: TickSummary | null | undefined): string[] {
  if (!summary) return [];
  const notes: string[] = [];
  const stale = summary.stale_buys_dropped ?? [];
  if (stale.length) {
    notes.push(t('Dropped buys on stale prices: {tickers}.', { tickers: stale.join(', ') }));
  }
  const conflicts = tickersOf(summary['open_order_conflicts']);
  if (conflicts.length) {
    notes.push(
      t('Skipped tickers with open orders at the broker: {tickers}.', {
        tickers: conflicts.join(', '),
      }),
    );
  }
  const unanswered = tickersOf(summary['unknown_held']);
  if (unanswered.length) {
    notes.push(
      t(
        'Held the other orders for {tickers}: the broker has not answered an earlier one yet. The next run decides again.',
        { tickers: unanswered.join(', ') },
      ),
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
