import type {
  EvidenceStepView,
  OptionRunDayView,
  OptionRunOrderView,
  OptionRunView,
  StartPaperRun,
} from '../../api/models';
import { formatDate, formatMoney, formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import type { CheckListItem } from '../../shared/ui/check-list';
import { MAX_UNDERLYINGS, splitTickers } from './options-view';

/** What a paper portfolio made for a strategy starts with. */
export const PAPER_CASH = 100_000;

/** The Greek and the English both come from the step's code, never its text. */
const STEP_TITLES: Record<EvidenceStepView['id'], string> = {
  backtest: msg('Backtest on real quotes'),
  paper_days: msg('Trading days on paper'),
  expiry: msg('One full expiry on paper'),
};

/** What one step of the evidence found, in one sentence. */
export function evidenceText(step: EvidenceStepView): string {
  const day = formatDate(step.on);
  if (step.id === 'backtest') {
    if (step.code === 'done') return t('It passed, tested up to {day}.', { day });
    if (step.code === 'failed') return t('The newest one failed, tested up to {day}.', { day });
    if (step.code === 'made_up')
      return t('It was tested on generated chains. It needs a test on real quotes.');
    if (step.code === 'few_quotes')
      return t('It passed on {have} days of real quotes. It needs {need}.', {
        have: step.have ?? 0,
        need: step.need ?? 0,
      });
    return t('Run a backtest with the same settings and its validation checks.');
  }
  if (step.id === 'paper_days') {
    return t('{have} of {need} days counted.', { have: step.have ?? 0, need: step.need ?? 0 });
  }
  if (step.code === 'done') return t('An option it opened on paper reached its expiry.');
  if (step.code === 'waiting') return t('The next expiry is {day}.', { day });
  return t('It has not opened an option on paper yet.');
}

/** The evidence as rows of the shared check list. */
export function evidenceItems(steps: readonly EvidenceStepView[]): CheckListItem[] {
  return steps.map((s) => ({
    key: s.id,
    title: STEP_TITLES[s.id],
    state: s.done ? 'passed' : s.code === 'failed' ? 'failed' : 'not_run',
    label: s.done || s.code === 'failed' ? null : t('Not yet'),
    detail: evidenceText(s),
  }));
}

/** The paper tape: one cell for each day needed, the counted ones printed. */
export function tapeCells(steps: readonly EvidenceStepView[]): boolean[] {
  const days = steps.find((s) => s.id === 'paper_days');
  const have = days?.have ?? 0;
  return Array.from({ length: days?.need ?? 0 }, (_, i) => i < have);
}

/** Recent days that did not count, so a gap in the tape has a reason. */
export function uncounted(days: readonly OptionRunDayView[]): number {
  return days.filter((d) => d.status !== 'ok').length;
}

/** What happened on one day, in one sentence. */
export function dayText(d: OptionRunDayView, currency: string): string {
  if (d.status === 'no_quotes')
    return t('No option quotes were stored for that day, so it does not count.');
  if (d.status === 'synthetic')
    return t('The stored quotes were generated, so the day does not count.');
  if (d.status === 'error')
    return t('The day stopped because of a problem on our side. It does not count.');
  const values = {
    filled: formatNumber(d.filled, { digits: 0 }),
    orders: formatNumber(d.orders, { digits: 0 }),
    worth: formatMoney(d.equity, { currency }),
  };
  return d.equity === null
    ? t('New orders: {orders}.', values)
    : t('New orders: {orders}. Filled: {filled}. Worth {worth}.', values);
}

/** "Up to €163.64, paid from cash" for an opening order. */
export function worstLossText(
  o: Pick<OptionRunOrderView, 'max_loss_eur' | 'covered_by'>,
): string | null {
  if (o.max_loss_eur === null) return null;
  const amount = formatMoney(o.max_loss_eur, { currency: 'EUR' });
  return o.covered_by === 'shares'
    ? t('{amount}, covered by the shares held', { amount })
    : t('{amount}, covered by cash', { amount });
}

export interface PaperRunForm {
  strategy: string;
  underlyings: string;
  cash: number | null;
}

export function defaultPaperRunForm(): PaperRunForm {
  return { strategy: '', underlyings: '', cash: PAPER_CASH };
}

/** Field to what is wrong, in words, before anything is sent. */
export function paperRunErrors(f: PaperRunForm): Record<string, string> {
  const out: Record<string, string> = {};
  if (!f.strategy) out['strategy'] = t('Pick a strategy.');
  const tickers = splitTickers(f.underlyings);
  const other = tickers.filter((x) => !x.endsWith('.US'));
  if (!tickers.length) out['underlyings'] = t('Name at least one underlying, such as AAPL.US.');
  else if (tickers.length > MAX_UNDERLYINGS)
    out['underlyings'] = t('At most {n} underlyings.', { n: MAX_UNDERLYINGS });
  else if (other.length)
    out['underlyings'] = t('Options trade on US listings only, not on {tickers}.', {
      tickers: other.join(', '),
    });
  if (f.cash === null || !(f.cash > 0)) out['cash'] = t('Starting cash must be above zero.');
  return out;
}

export function buildPaperRun(f: PaperRunForm, params: Record<string, unknown>): StartPaperRun {
  return {
    strategy: f.strategy,
    underlyings: splitTickers(f.underlyings),
    params,
    cash: f.cash ?? PAPER_CASH,
  };
}

/** Runs still going, then the rest. */
export function splitRuns(runs: readonly OptionRunView[]): {
  running: OptionRunView[];
  stopped: OptionRunView[];
} {
  return {
    running: runs.filter((r) => r.status === 'running'),
    stopped: runs.filter((r) => r.status !== 'running'),
  };
}
