import type { HaltView } from '../../api/models';

const KIND_TEXT: Record<HaltView['kind'], string> = {
  kill: 'Stop trading',
  day_loss: 'daily loss limit',
  month_loss: 'monthly loss breaker',
  week_loss: 'weekly loss breaker',
  drawdown: 'drawdown breaker',
  operational: 'operational halt',
  runaway: 'runaway order halt',
  broker_drift: 'broker drift halt',
  intraday_loss: 'intraday loss halt',
};

type HaltSource = NonNullable<HaltView['source']>;

/** Where a halt was turned on, after "Trading stopped" (REQ-UX-XAREA-3). */
const SOURCE_TEXT: Record<HaltSource, string | null> = {
  console: null,
  telegram: 'in Telegram',
  cli: 'from the command line',
  api: 'with an API token',
  assistant: 'by the assistant',
  system: 'by Stonks',
};

/**
 * "in Telegram", "from the command line", ... for a halt turned on outside
 * the console, or null (the console itself, or not known).
 */
export function haltSourceText(source: HaltView['source']): string | null {
  return source ? (SOURCE_TEXT[source] ?? null) : null;
}

export type HaltScope = Pick<HaltView, 'scope' | 'portfolio_id' | 'user_id'>;

/**
 * Who a halt covers, in trader words (UX-17): "Every portfolio", "Your
 * portfolios", "Portfolio Main book". Never an id: a portfolio whose name
 * is unknown is "One portfolio", another trader's is "A trader's portfolios".
 */
export function haltScopeText(
  h: HaltScope,
  names: ReadonlyMap<string, string> = new Map(),
  meId: string | null = null,
): string {
  if (h.scope === 'portfolio') {
    const name = h.portfolio_id ? names.get(h.portfolio_id) : undefined;
    return name ? `Portfolio ${name}` : 'One portfolio';
  }
  if (h.scope === 'user') {
    return !h.user_id || h.user_id === meId ? 'Your portfolios' : "A trader's portfolios";
  }
  return 'Every portfolio';
}

export interface HaltSummary {
  /** `kill` for a kill switch, `halt` for a breaker or operational halt. */
  tone: 'kill' | 'halt';
  title: string;
  text: string;
}

/**
 * What the app says about the active halts, or null when trading is not
 * halted. `scopeText` names who each halt covers (the shell passes one
 * that knows portfolio names).
 */
export function haltSummary(
  active: readonly HaltView[],
  scopeText: (h: HaltScope) => string = (h) => haltScopeText(h),
): HaltSummary | null {
  const halts = active.filter((h) => h.active);
  if (!halts.length) return null;
  const kills = halts.filter((h) => h.kind === 'kill');
  const shown = kills.length ? kills : halts;
  const scopes = [...new Set(shown.map(scopeText))].join(', ');
  const what = halts.some((h) => h.halt === 'all')
    ? 'No new orders go out'
    : 'New buys are stopped, sells still go out';
  if (kills.length) {
    // One place turned every shown kill on: say where ("Trading stopped in Telegram.").
    const sources = [...new Set(kills.map((h) => haltSourceText(h.source)))];
    const where = sources.length === 1 && sources[0] ? ` ${sources[0]}` : '';
    return {
      tone: 'kill',
      title: `Trading stopped${where}.`,
      text: `${scopes}. ${what} until someone resumes trading.`,
    };
  }
  const kinds = [...new Set(halts.map((h) => KIND_TEXT[h.kind]))].join(', ');
  const title = halts.length === 1 ? 'Trading halted.' : `${halts.length} halts active.`;
  return { tone: 'halt', title, text: `${scopes}: ${kinds}. ${what} until it is cleared.` };
}

/** What decides whether a halt covers the portfolio picked in the rail. */
export interface HaltCoverContext {
  /** The portfolio picked in the rail (or the default one), or null. */
  picked: { id: string } | null;
  /** The ids of the signed-in person's portfolios. */
  mine: ReadonlySet<string>;
  meId: string | null;
  /** False until the portfolio list has loaded: then every halt covers, so no stop hides. */
  known: boolean;
}

/**
 * Does `h` cover the picked portfolio (docs/design/ux-ease.md, Halt scope)?
 * A global halt, a halt on its owner's portfolios (the picked one is always
 * the signed-in person's) or a halt on that portfolio does. With nothing
 * picked, a halt on any of the person's portfolios does.
 */
export function haltCovers(h: HaltScope, ctx: HaltCoverContext): boolean {
  if (!ctx.known || h.scope === 'global') return true;
  if (h.scope === 'user') return !h.user_id || h.user_id === ctx.meId;
  if (!h.portfolio_id) return true;
  return ctx.picked ? h.portfolio_id === ctx.picked.id : ctx.mine.has(h.portfolio_id);
}

/**
 * The neutral chip for active halts that do not cover the picked portfolio:
 * "1 other portfolio stopped", "2 other portfolios stopped". Each portfolio
 * (or each other trader) counts once. Null when there are none.
 */
export function otherHaltsText(others: readonly HaltView[]): string | null {
  const targets = new Set(
    others
      .filter((h) => h.active)
      .map((h) => (h.scope === 'user' ? `u:${h.user_id}` : `p:${h.portfolio_id}`)),
  );
  const n = targets.size;
  if (!n) return null;
  return `${n} other ${n === 1 ? 'portfolio' : 'portfolios'} stopped`;
}
