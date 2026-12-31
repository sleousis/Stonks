import type { SubscriptionView } from '../../api/subscriptions.service';
import type { TicketLine } from '../../core/confirm/confirm.service';
import { msg, t } from '../../core/i18n/translate';
import { toTraderWords } from '../governance-labels';

/** Approve each trade and Automatic both pass the auto gate first. */
export function isGatedMode(mode: string): boolean {
  return mode === 'approve' || mode === 'auto';
}

const PAPER_DAYS = /paper trading day/i;
/** The server says "auto mode needs a portfolio" or "... a broker portfolio" (PO-02). */
const NEEDS_PORTFOLIO = /needs a (broker )?portfolio/i;

/** Both gated modes need a broker portfolio, and this follow has none yet. */
export function needsBrokerPortfolio(sub: SubscriptionView): boolean {
  return sub.auto_blockers.some((b) => NEEDS_PORTFOLIO.test(b));
}

function shortOfPaperDays(sub: SubscriptionView): boolean {
  return sub.paper_days_completed < sub.paper_days_required;
}

/** "Your paper days: 4 of 20.", or null once the count is met (F4, NB-13). */
export function paperProgress(sub: SubscriptionView): string | null {
  if (!shortOfPaperDays(sub)) return null;
  return t('Your paper days: {done} of {needed}.', {
    done: sub.paper_days_completed,
    needed: sub.paper_days_required,
  });
}

/** The server's reasons about the person (`accounts/real_money.py`), for the translation. */
export const PERSON_BLOCKERS: readonly string[] = [
  msg('The account is not active.'),
  msg('Real money needs the trader role.'),
  msg('Verify your email address.'),
  msg('Set up an authenticator app.'),
  msg('Accept the terms.'),
  msg('Accept the risk notice.'),
  msg('Accept the terms and the risk notice.'),
];

/** Whatever else the server's auto gate reported, besides paper days and the portfolio. */
export function otherBlockers(sub: SubscriptionView): string[] {
  return sub.auto_blockers
    .filter((b) => !PAPER_DAYS.test(b) && !NEEDS_PORTFOLIO.test(b))
    .map((b) => t(sentence(toTraderWords(b))));
}

/** Whether the gate keeps Approve each trade and Automatic closed for this follow. */
export function gatedModesLocked(sub: SubscriptionView): boolean {
  return shortOfPaperDays(sub) || sub.auto_blockers.length > 0;
}

/**
 * The one short line that stands in for the two closed modes (FR-03), or
 * null when they may be turned on. Both modes need a broker portfolio and
 * the paper days, so the line names both whenever both are missing.
 */
export function lockedModesLine(sub: SubscriptionView): string | null {
  if (!gatedModesLocked(sub)) return null;
  const broker = needsBrokerPortfolio(sub);
  const days = shortOfPaperDays(sub);
  const n = sub.paper_days_required;
  if (broker && days)
    return t('More modes unlock with a broker portfolio after {n} paper days.', { n });
  if (days) return t('More modes unlock after {n} paper days.', { n });
  if (broker) return t('More modes unlock with a broker portfolio.');
  return t('More modes are closed for now.');
}

/**
 * How far this follow has come and anything else the gate reported, in
 * plain words, or null when there is nothing to add. Alerts only follows
 * collect no paper days, so they get no count.
 */
export function blockerDetail(sub: SubscriptionView): string | null {
  const days = sub.mode === 'notify' ? null : paperProgress(sub);
  const reasons = [days, ...otherBlockers(sub)].filter((r): r is string => r !== null);
  return reasons.length ? reasons.join(' ') : null;
}

/**
 * Why a running Approve each trade or Automatic follow stopped, and how it
 * starts again, in plain words, or null while it runs. The server keeps a
 * code and a detail ("portfolio_paused: away for a week",
 * `production/auto_pause.py`), which nobody should have to read.
 */
export function pausedNote(sub: SubscriptionView): string | null {
  const raw = sub.paused_reason?.trim();
  if (!raw) return null;
  const mode =
    sub.mode === 'approve' ? t('Approve each trade is paused.') : t('Automatic is paused.');
  return `${mode} ${pausedBecause(raw)}`;
}

function pausedBecause(raw: string): string {
  const cut = raw.indexOf(':');
  const code = cut < 0 ? raw : raw.slice(0, cut);
  const detail = cut < 0 ? '' : raw.slice(cut + 1).trim();
  const again = t('To start it again, turn this follow off and on.');
  const afterResume = t('Once the portfolio runs again, turn this follow off and on to start it.');
  switch (code) {
    case 'portfolio_paused':
      return `${
        detail
          ? t('You paused its portfolio: “{reason}”.', { reason: detail })
          : t('You paused its portfolio.')
      } ${afterResume}`;
    case 'portfolio_archived':
      return `${
        detail
          ? t('You put its portfolio in the archive: “{reason}”.', { reason: detail })
          : t('You put its portfolio in the archive.')
      } ${afterResume}`;
    case 'strategy_not_active':
      return `${
        detail === 'shadow'
          ? t('The strategy went back on trial.')
          : detail === 'retired'
            ? t('The strategy was stopped.')
            : t('The strategy is not approved.')
      } ${t('It can start again once the strategy is approved.')}`;
    case 'user_viewer':
      return `${t('Your account could no longer trade.')} ${again}`;
    case 'user_disabled':
      return `${t('Your account was turned off.')} ${again}`;
    case 'connection_removed':
      return `${t('Its broker connection was removed.')} ${again}`;
    case 'broker_drift':
      return `${t('The holdings at the broker do not match the ones in Stonks.')} ${again}`;
    case 'broker_error':
      return `${
        detail
          ? sentence(t('The broker gave an error: {detail}', { detail }))
          : t('The broker gave an error.')
      } ${again}`;
    default:
      return `${sentence(toTraderWords(raw))} ${again}`;
  }
}

function sentence(text: string): string {
  const s = text.trim();
  const capital = s.charAt(0).toUpperCase() + s.slice(1);
  return /[.!?]$/.test(capital) ? capital : `${capital}.`;
}

/**
 * The auto gate as ticket lines, each check passed or failed in words
 * (ACCT-UX-5): the paper days, the broker portfolio and anything else the
 * server's gate reported.
 */
export function gateChecklist(sub: SubscriptionView): TicketLine[] {
  const days = { done: sub.paper_days_completed, needed: sub.paper_days_required };
  const lines: TicketLine[] = [
    {
      label: t('Paper days'),
      value: shortOfPaperDays(sub)
        ? t('Failed, {done} of {needed}', days)
        : t('Passed, {done} of {needed}', days),
    },
    {
      label: t('Broker portfolio'),
      value: needsBrokerPortfolio(sub) ? t('Failed, none linked') : t('Passed'),
    },
  ];
  for (const reason of otherBlockers(sub)) {
    lines.push({ label: t('Other check'), value: t('Failed, {reason}', { reason }), text: true });
  }
  return lines;
}
