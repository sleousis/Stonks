import type { HaltView } from '../../api/models';
import type { PortfolioRef } from '../../api/portfolios.service';
import { formatDateTime } from '../format/format';
import { msg, t } from '../i18n/translate';
import { liveIn } from '../portfolio/portfolio-context.service';

const KIND_TEXT: Record<HaltView['kind'], string> = {
  kill: msg('Stop trading'),
  day_loss: msg('daily loss limit'),
  month_loss: msg('monthly loss breaker'),
  week_loss: msg('weekly loss breaker'),
  drawdown: msg('drawdown breaker'),
  operational: msg('operational halt'),
  runaway: msg('runaway order halt'),
  broker_drift: msg('broker drift halt'),
  intraday_loss: msg('intraday loss halt'),
};

/** "Stop trading", "drawdown breaker": a halt's kind in trader words. */
export function haltKindText(kind: HaltView['kind']): string {
  return t(KIND_TEXT[kind] ?? kind);
}

/**
 * The active halt that holds an order of `side` in `portfolioId`, or null:
 * a global halt, the owner's own user halt, or a halt on that portfolio.
 * A buys-only halt never holds a sell.
 */
export function haltHolding(
  halts: readonly HaltView[],
  order: { portfolio_id: string; side: string },
  meId: string | null = null,
): HaltView | null {
  return (
    halts.find(
      (h) =>
        h.active &&
        (h.halt === 'all' || order.side === 'buy') &&
        (h.scope === 'global' ||
          (h.scope === 'user' && (!h.user_id || h.user_id === meId)) ||
          (h.scope === 'portfolio' && h.portfolio_id === order.portfolio_id)),
    ) ?? null
  );
}

/**
 * Whether a halt covers real money: the server's own answer (`real_money`),
 * or a portfolio in the reader's list. A portfolio neither speaks for counts
 * as real money.
 */
export function haltIsLive(
  h: Pick<HaltView, 'scope' | 'portfolio_id' | 'real_money'>,
  options: readonly Pick<PortfolioRef, 'id' | 'trading' | 'is_default'>[],
): boolean {
  if (h.real_money) return true;
  if (h.scope === 'portfolio') {
    return liveIn(options, h.portfolio_id) ?? h.real_money !== false;
  }
  return options.some((p) => p.trading === 'live');
}

type HaltSource = NonNullable<HaltView['source']>;

/** Where a halt was turned on, after "Trading stopped" (REQ-UX-XAREA-3). */
const SOURCE_TEXT: Record<HaltSource, string | null> = {
  console: null,
  telegram: msg('in Telegram'),
  cli: msg('on the server'),
  api: msg('with an API token'),
  assistant: msg('by the assistant'),
  system: msg('by Stonks'),
};

/**
 * "in Telegram", "on the server", ... for a halt turned on outside
 * the console, or null (the console itself, or not known).
 */
export function haltSourceText(source: HaltView['source']): string | null {
  if (!source) return null;
  const text = SOURCE_TEXT[source];
  return text ? t(text) : null;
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
    return name ? t('Portfolio {name}', { name }) : t('One portfolio');
  }
  if (h.scope === 'user') {
    return !h.user_id || h.user_id === meId ? t('Your portfolios') : t("A trader's portfolios");
  }
  return t('Every portfolio');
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
    ? t('No new orders go out')
    : t('New buys are stopped, sells still go out');
  if (kills.length) {
    // One place turned every shown kill on: say where ("Trading stopped in Telegram.").
    const sources = [...new Set(kills.map((h) => haltSourceText(h.source)))];
    const where = sources.length === 1 && sources[0] ? ` ${sources[0]}` : '';
    return {
      tone: 'kill',
      title: where ? t('Trading stopped {where}.', { where: where.trim() }) : t('Trading stopped.'),
      text: t('{scopes}. {what} until someone resumes trading.', { scopes, what }),
    };
  }
  const kinds = [...new Set(halts.map((h) => t(KIND_TEXT[h.kind])))].join(', ');
  const title =
    halts.length === 1 ? t('Trading halted.') : t('{n} halts active.', { n: halts.length });
  return {
    tone: 'halt',
    title,
    text: t('{scopes}: {kinds}. {what} until it is cleared.', { scopes, kinds, what }),
  };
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
  return n === 1
    ? t('{n} other portfolio stopped', { n })
    : t('{n} other portfolios stopped', { n });
}

/**
 * Who started or ended a halt, in words: "You", the person's name, or
 * "Automatic" for a rule, a check or the server. Never an id (AO-17).
 */
export function actorText(
  actor: string | null | undefined,
  meId: string | null,
  names: ReadonlyMap<string, string> = new Map(),
): string {
  const raw = (actor ?? '').trim();
  const person = raw.startsWith('user:') || raw.startsWith('usr_');
  if (!person) return t('Automatic');
  const id = raw.replace(/^user:/, '');
  if (id === meId) return t('You');
  return names.get(id) ?? t('Another person');
}

/** "You, 10 Oct 15:39": who started a halt and when. */
export function startedText(h: HaltView, meId: string | null, names?: ReadonlyMap<string, string>) {
  return `${actorText(h.tripped_by, meId, names)}, ${formatDateTime(h.tripped_at)}`;
}

/**
 * The halt that stops most in `portfolioId`, or null: one that stops every
 * order before one that only stops buys, Stop trading before a breaker.
 */
export function haltOnPortfolio(
  halts: readonly HaltView[],
  portfolioId: string,
  meId: string | null = null,
): HaltView | null {
  const on = halts.filter((h) =>
    haltHolding([h], { portfolio_id: portfolioId, side: 'buy' }, meId),
  );
  const rank = (h: HaltView) => (h.halt === 'all' ? 0 : 2) + (h.kind === 'kill' ? 0 : 1);
  return on.sort((a, b) => rank(a) - rank(b))[0] ?? null;
}

/** Why an action is off: "Trading is stopped for Main book." (REQ-UX-STATE-4). */
export function haltBlockedText(h: Pick<HaltView, 'halt'>, portfolio: string): string {
  return h.halt === 'all'
    ? t('Trading is stopped for {portfolio}.', { portfolio })
    : t('New buys are stopped for {portfolio}. Sells still go out.', { portfolio });
}
