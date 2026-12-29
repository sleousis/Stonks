import type { InsightsView, RiskPolicy } from '../../api/models';
import { formatNumber, formatPercent } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';

/** How close one measure is to its limit. `unknown`: there is a limit but no reading. */
export type LimitStatus = 'ok' | 'near' | 'over' | 'unknown' | 'none';

export interface LimitRow {
  key: string;
  label: string;
  now: string;
  limit: string;
  /** now / limit, for the meter (null without a limit or a reading). */
  usage: number | null;
  status: LimitStatus;
  /** Glossary key for the help tip. */
  help?: string;
  /** The limit is your own, stricter than the system one. */
  yours?: boolean;
}

/** A reading this share of its limit or more counts as near. */
export const NEAR_SHARE = 0.8;

type Fmt = (n: number | null | undefined) => string;
const pct: Fmt = (n) => formatPercent(n, { digits: 1 });
const count: Fmt = (n) => formatNumber(n, { digits: 0 });

function status(now: number | null, limit: number | null): LimitStatus {
  if (limit == null || !(limit > 0)) return 'none';
  if (now == null) return 'unknown';
  if (now > limit) return 'over';
  return now >= limit * NEAR_SHARE ? 'near' : 'ok';
}

function row(
  key: string,
  label: string,
  now: number | null,
  limit: number | null,
  fmt: Fmt,
  help?: string,
): LimitRow {
  const hasLimit = limit != null && limit > 0;
  return {
    key,
    label: t(label),
    now: fmt(now),
    limit: hasLimit ? fmt(limit) : t('No limit'),
    usage: hasLimit && now != null ? Math.max(0, now / limit) : null,
    status: status(now, hasLimit ? limit : null),
    help,
  };
}

const CLASS_WORDS: Record<string, string> = {
  equity: msg('equities'),
  crypto: msg('crypto'),
  commodity: msg('commodities'),
  bond: msg('bonds'),
};

function classWord(cls: string): string {
  return t(CLASS_WORDS[cls] ?? cls);
}

function weightOf(slices: { key: string; weight: number | null }[], key: string): number | null {
  return slices.find((s) => s.key === key)?.weight ?? null;
}

function largest(slices: { key: string; weight: number | null }[]): number | null {
  const weights = slices.filter((s) => s.key !== 'cash' && s.weight != null).map((s) => s.weight!);
  return weights.length ? Math.max(...weights) : null;
}

/** Your own limits that are stricter than the system's, by policy key. */
function stricter(policy: RiskPolicy | null, system: RiskPolicy | null): Set<string> {
  const out = new Set<string>();
  if (!policy || !system) return out;
  for (const key of ['max_weight_per_ticker', 'max_open_positions'] as const) {
    const mine = policy[key];
    const base = system[key];
    if (mine != null && (base == null || mine < base)) out.add(key);
  }
  const cash = policy.cash_buffer_fraction ?? 0;
  if (cash > (system.cash_buffer_fraction ?? 0)) out.add('cash_buffer_fraction');
  return out;
}

/**
 * Each measure of the portfolio next to the limit it trades under, so a
 * trader sees how close it is before a rule clips an order or a halt trips.
 * `policy` is the limit that applies: your own limits where they are
 * stricter (`GET /api/risk/limits`, `effective`). Pass `system` too and the
 * rows where your own limit applies say so. Any input may be missing (still
 * loading or failed): its rows then show no reading.
 */
export function limitRows(
  insights: InsightsView | null,
  policy: RiskPolicy | null,
  system: RiskPolicy | null = null,
): LimitRow[] {
  const yours = stricter(policy, system);
  const rules = policy?.rules ?? {};
  const conc = insights?.risk.concentration ?? null;
  const alloc = insights?.allocation ?? null;
  const exposure = insights?.exposure ?? null;
  const stats = insights?.risk.holdings ?? insights?.risk.history ?? null;
  const drawdown = insights?.risk.history?.current_drawdown ?? null;
  // An all-cash book reads 0% here. One whose holdings are all left out has no reading.
  const leftOut = (insights?.unpriced.length ?? 0) + (insights?.unconverted?.length ?? 0);
  const none = conc?.holdings === 0 && !leftOut ? 0 : null;
  // A cap of 100% of the book caps nothing.
  const cap = policy?.max_weight_per_ticker ?? null;
  const maxTicker = cap != null && cap < 1 ? cap : null;

  const topWeight = row(
    'top_weight',
    msg('Largest holding'),
    conc?.top_weight ?? none,
    maxTicker,
    pct,
  );
  topWeight.yours = yours.has('max_weight_per_ticker');
  const positions = row(
    'positions',
    msg('Open positions'),
    conc ? conc.holdings : null,
    policy?.max_open_positions ?? null,
    count,
  );
  positions.yours = yours.has('max_open_positions');
  const rows: LimitRow[] = [
    topWeight,
    positions,
    row(
      'sector',
      msg('Largest sector'),
      alloc ? (largest(alloc.sector) ?? none) : null,
      rules.sector_cap?.max_weight_per_sector ?? null,
      pct,
    ),
  ];
  const cashFloor = policy?.cash_buffer_fraction ?? 0;
  if (cashFloor > 0) {
    // A floor, not a cap: under it is the problem.
    const cash = alloc ? (weightOf(alloc.asset_class, 'cash') ?? 0) : null;
    const below = cash != null && cash < cashFloor;
    rows.push({
      key: 'cash',
      label: t('Cash kept'),
      now: pct(cash),
      limit: t('at least {share}', { share: pct(cashFloor) }),
      usage: cash == null ? null : below ? 1 : Math.min(1, cashFloor / Math.max(cash, 1e-9)),
      status: cash == null ? 'unknown' : below ? 'over' : 'ok',
      yours: yours.has('cash_buffer_fraction'),
    });
  }
  for (const [cls, cap] of Object.entries(policy?.max_weight_per_asset_class ?? {})) {
    const now = alloc ? (weightOf(alloc.asset_class, cls) ?? 0) : null;
    rows.push(
      row(`class:${cls}`, t('Weight in {class}', { class: classWord(cls) }), now, cap, pct),
    );
  }
  rows.push(
    row(
      'gross',
      msg('Gross exposure'),
      exposure?.gross ?? null,
      rules.gross_exposure?.max_gross ?? null,
      pct,
      'gross_exposure',
    ),
  );
  const net = row(
    'net',
    msg('Net exposure'),
    exposure?.net ?? null,
    rules.net_exposure?.max_net ?? null,
    pct,
    'net_exposure',
  );
  const minNet = rules.net_exposure?.min_net ?? null;
  if (minNet != null) {
    net.limit = t('{low} to {high}', {
      low: pct(minNet),
      high: net.status === 'none' ? t('any') : net.limit,
    });
    if (exposure?.net == null) net.status = 'unknown';
    else if (exposure.net < minNet) net.status = 'over';
    else if (net.status === 'none') net.status = 'ok';
  }
  rows.push(net);
  rows.push(
    row(
      'volatility',
      msg('Volatility, per year'),
      stats?.volatility ?? null,
      rules.portfolio_vol?.vol_cap ?? null,
      pct,
      'volatility',
    ),
    row(
      'drawdown',
      msg('Drawdown from the peak'),
      drawdown == null ? null : Math.abs(drawdown),
      rules.circuit_breaker?.max_drawdown_halt ?? null,
      pct,
      'drawdown',
    ),
  );
  return rows;
}

/** Plain words for a measure that has no limit, in the order they show. */
const NO_LIMIT_WORDS: Record<string, string> = {
  top_weight: msg('the largest holding'),
  positions: msg('open positions'),
  sector: msg('sector'),
  gross: msg('exposure'),
  net: msg('exposure'),
  volatility: msg('volatility'),
  drawdown: msg('drawdown'),
};

/**
 * "Not limited by the system: sector, exposure, volatility or drawdown.", or
 * '' when every row has one. Said last, after the limits that do apply
 * (F19): it reads as a gap to fill, not as "nothing protects me".
 */
export function noLimitText(rows: LimitRow[]): string {
  const words = [
    ...new Set(
      rows
        .filter((r) => r.status === 'none')
        .map((r) => (NO_LIMIT_WORDS[r.key] ? t(NO_LIMIT_WORDS[r.key]) : r.label.toLowerCase())),
    ),
  ];
  if (words.length === 0) return '';
  const list =
    words.length === 1
      ? words[0]
      : t('{list} or {last}', { list: words.slice(0, -1).join(', '), last: words.at(-1) ?? '' });
  return t('Not limited by the system: {list}.', { list });
}

/** Words for a status, shown next to the meter (never colour alone). */
export const STATUS_TEXT: Record<LimitStatus, string> = {
  ok: msg('Within limit'),
  near: msg('Near the limit'),
  over: msg('Over the limit'),
  unknown: msg('No reading'),
  none: msg('No limit set'),
};
