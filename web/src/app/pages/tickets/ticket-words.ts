import type { HaltView } from '../../api/models';
import type { TicketStatus, TicketView } from '../../api/tickets.service';
import {
  formatDateTime,
  formatMoney,
  formatPercent,
  marketDateTime,
} from '../../core/format/format';
import { haltHolding, haltKindText, haltSourceText } from '../../core/halts/halt-view';
import { msg, t } from '../../core/i18n/translate';
import { brokerWords } from '../../shared/broker-words';
import { type RuleNumbers, ruleNumbersText } from '../../shared/rule-numbers';
import type { PillForm, PillTone } from '../../shared/ui/status-pill';
import { plainValue } from '../../core/http/open-enum';

/** A ticket's status in trader words, with the pill it shows as. */
export interface TicketStatusLook {
  label: string;
  tone: PillTone;
  form: PillForm;
}

const LOOKS: Record<TicketStatus, TicketStatusLook> = {
  awaiting_approval: { label: msg('Waiting for you'), tone: 'warn', form: 'lamp' },
  approved: { label: msg('Approved'), tone: 'info', form: 'lamp' },
  rejected: { label: msg('Rejected'), tone: 'neutral', form: 'receipt' },
  expired: { label: msg('Expired'), tone: 'neutral', form: 'receipt' },
  submitted: { label: msg('Sent'), tone: 'progress', form: 'working' },
  filled: { label: msg('Filled'), tone: 'positive', form: 'receipt' },
  unfilled: { label: msg('Not filled'), tone: 'neutral', form: 'receipt' },
  cancelled: { label: msg('Cancelled'), tone: 'neutral', form: 'receipt' },
  failed: { label: msg('Refused by the broker'), tone: 'negative', form: 'receipt' },
};

/** The server's reason for a ticket that ran out of time and nothing else. */
const DEADLINE = 'not sent by the submit deadline';

/** An approved ticket a halt holds back: nothing is sent until it ends. */
const HELD: TicketStatusLook = { label: msg('Held'), tone: 'warn', form: 'lamp' };

/** The pill for a status; `held` marks an approved ticket a halt holds back. */
export function ticketStatusLook(status: string, held = false): TicketStatusLook {
  const look = held && status === 'approved' ? HELD : LOOKS[status as TicketStatus];
  return look
    ? { ...look, label: t(look.label) }
    : { label: plainValue(status), tone: 'neutral', form: 'lamp' };
}

/**
 * What a plan's ticket costs, in the plan's currency and as a share of the
 * buy (REQ-LEAD-COST-1). Null for a ticket no plan made.
 */
export function planCostText(ticket: Pick<TicketView, 'plan_cost'>): string | null {
  const c = ticket.plan_cost;
  if (!c) return null;
  const cash = (v: number) => formatMoney(v, { currency: c.currency });
  const figures = {
    total: cash(c.commission + c.conversion),
    share: formatPercent(c.share),
    conversion: cash(c.conversion),
  };
  const line = c.conversion
    ? t(
        'Costs about {total}, {share} of this buy. {conversion} of it is for changing money.',
        figures,
      )
    : t('Costs about {total}, {share} of this buy.', figures);
  return c.warn ? `${line} ${t('That is above 1%.')}` : line;
}

/** Whether a regular investing plan made the ticket, not a strategy. */
export function fromPlan(ticket: Pick<TicketView, 'reason'>): boolean {
  return !!ticket.reason?.['plan_id'];
}

/** The heading over tickets: where they come from. */
export function ticketSourceWords(tickets: readonly TicketView[]): string {
  const plans = tickets.filter(fromPlan).length;
  if (!plans) return t('From strategies you follow');
  return plans === tickets.length ? t('From your plans') : t('From your strategies and plans');
}

/** Why a ticket waits for a person, in one plain sentence. */
export function holdWords(hold: TicketView['hold'], ofPlan = false): string | null {
  if (hold === 'approve_mode') {
    return ofPlan
      ? t('You approve each buy of this plan.')
      : t('You approve each trade of this strategy.');
  }
  if (hold === 'runaway') {
    return t('Held for you: this run tried to close more positions than the limit allows.');
  }
  if (hold === 'hard_to_borrow') {
    return t('Held for you: this short sale is hard to borrow, so its borrow fee is high.');
  }
  if (hold === 'options') {
    return t(
      'Held for you: every option order waits for your approval. Its limit sits at the mid.',
    );
  }
  return null;
}

/** How the words say where an approved ticket goes. */
type Destination = Pick<TicketView, 'sends_to' | 'submit_after' | 'expires_at'> &
  Partial<Pick<TicketView, 'exchange_time_zone'>>;

/**
 * Where an approved ticket goes and when, in one sentence (REQ-EXEC-TKT-20).
 * "Your broker" is said only when a broker gets it: a book on broker paper
 * names the paper account, and one with no broker says nothing is sent.
 */
export function destinationWords(ticket: Destination, now = Date.now()): string {
  const opens = Date.parse(ticket.submit_after);
  const time = marketDateTime(
    opens > now ? ticket.submit_after : ticket.expires_at,
    ticket.exchange_time_zone,
  );
  if (ticket.sends_to === 'none') {
    return t(
      'This portfolio has no broker connected, so nothing is sent unless you connect one before {time}.',
      { time: marketDateTime(ticket.expires_at, ticket.exchange_time_zone) },
    );
  }
  if (ticket.sends_to === 'broker_paper') {
    return opens > now
      ? t("It goes to your broker's paper account around {time}.", { time })
      : t("It goes to your broker's paper account before {time}.", { time });
  }
  return opens > now
    ? t('It goes to your broker around {time}.', { time })
    : t('It goes to your broker before {time}.', { time });
}

/** A shared ticket's pill: it waits for its owner, never for the reader. */
export function sharedTicketLook(status: string): TicketStatusLook {
  const look = ticketStatusLook(status);
  return status === 'awaiting_approval' ? { ...look, label: t('Waiting for its owner') } : look;
}

/**
 * What became of a ticket in a portfolio somebody shares with you: the same
 * facts as `ticketStatusDetail`, said about its owner.
 */
export function sharedTicketDetail(ticket: TicketView): string {
  switch (ticket.status) {
    case 'awaiting_approval':
      return t('Expires {time} unless its owner approves it.', {
        time: marketDateTime(ticket.expires_at, ticket.exchange_time_zone),
      });
    case 'approved':
      return ticket.sends_to === 'none'
        ? t('Approved. The portfolio has no broker connected, so nothing is sent.')
        : t('Approved. It goes to the broker before the open.');
    case 'submitted':
      return t('Sent to the broker.');
    case 'rejected': {
      const why = (ticket.decision_reason ?? ticket.status_reason ?? '').trim();
      return why
        ? t('Rejected: {why}. Nothing was sent.', { why })
        : t('Rejected. Nothing was sent.');
    }
    default:
      return ticketStatusDetail(ticket) ?? '';
  }
}

/**
 * Who decided, in trader words: the system for auto books, else the person,
 * and where when not in the console ("You, in Telegram", REQ-UX-XAREA-3).
 */
export function deciderWords(
  actor: string | null | undefined,
  source: TicketView['decided_source'] = null,
): string {
  if (!actor) return '–';
  if (actor.startsWith('service:')) return t('Automatic');
  const where = haltSourceText(source ?? null);
  return where ? `${t('You')}, ${where}` : t('You');
}

/** How an approval was confirmed, in trader words (REQ-UX-AUDIT-3). */
export function confirmedWords(ticket: Pick<TicketView, 'decided_with'>): string | null {
  if (ticket.decided_with === 'code') return t('With a fresh code');
  if (ticket.decided_with === 'typed') return t('Typed on the server');
  return null;
}

/** How far back the History tab looks. Nothing is ever deleted, so `all` is the default. */
export type HistoryRange = 'all' | '30' | '90' | '365';

export const HISTORY_RANGES: readonly { value: HistoryRange; label: string }[] = [
  { value: 'all', label: msg('All') },
  { value: '30', label: msg('30 days') },
  { value: '90', label: msg('90 days') },
  { value: '365', label: msg('1 year') },
];

/** The ticket was decided (or written, when nobody decided it) within the range. */
export function inRange(
  ticket: Pick<TicketView, 'decided_at' | 'created_at'>,
  range: HistoryRange,
  now = Date.now(),
): boolean {
  if (range === 'all') return true;
  const at = Date.parse(ticket.decided_at ?? ticket.created_at);
  return at >= now - Number(range) * 24 * 3600 * 1000;
}

/** The rules that changed or checked the order, as short lines. */
export function ruleLines(ticket: TicketView): string[] {
  return ticket.rules
    .map((r) => {
      const rule = typeof r['rule'] === 'string' ? r['rule'].replace(/_/g, ' ') : 'rule';
      const reason = typeof r['reason'] === 'string' ? r['reason'] : '';
      const numbers = ruleNumbersText(r as RuleNumbers);
      const line = reason ? `${rule}: ${reason}` : rule;
      return numbers ? `${line}. ${numbers}` : line;
    })
    .slice(0, 4);
}

/**
 * What became of a ticket, in one plain sentence (REQ-EXEC-TKT-15):
 * waiting (and why), approved, held (by which halt), sent, expired ("Nothing
 * was sent"), rejected (who, and why), refused by the broker (its reason).
 * `halts` are the active halts, so an approved ticket a halt holds says so.
 */
export function ticketStatusDetail(
  ticket: TicketView,
  halts: readonly HaltView[] = [],
  meId: string | null = null,
): string | null {
  switch (ticket.status) {
    case 'awaiting_approval':
      return holdWords(ticket.hold, fromPlan(ticket)) ?? t('Waiting for you.');
    case 'approved': {
      const halt = haltHolding(halts, ticket, meId);
      if (halt) {
        return t('Held by {halt}. Nothing is sent until it ends.', {
          halt: haltKindText(halt.kind),
        });
      }
      // The exchange paused the market. Stonks asks again until the ticket expires.
      if (ticket.status_reason) {
        return `${brokerWords(ticket.status_reason)} ${t('Stonks tries again until {time}.', {
          time: marketDateTime(ticket.expires_at, ticket.exchange_time_zone),
        })}`;
      }
      const where = decidedWhere(ticket);
      return `${where ? t('Approved {where}.', { where }) : t('Approved.')} ${destinationWords(ticket)}`;
    }
    case 'submitted':
      return ticket.submitted_at
        ? t('Sent to your broker {time}.', { time: formatDateTime(ticket.submitted_at) })
        : t('Sent to your broker.');
    case 'expired':
      if (ticket.decided_by && ticket.status_reason && ticket.status_reason !== DEADLINE) {
        return t('Expired {time}. {why}', {
          time: marketDateTime(ticket.expires_at, ticket.exchange_time_zone),
          why: brokerWords(ticket.status_reason),
        });
      }
      if (ticket.decided_by) {
        return t('Approved, but not sent by {time}, so it expired. Nothing was sent.', {
          time: marketDateTime(ticket.expires_at, ticket.exchange_time_zone),
        });
      }
      return t('Expired {time} without approval. Nothing was sent.', {
        time: marketDateTime(ticket.expires_at, ticket.exchange_time_zone),
      });
    case 'rejected': {
      const why = (ticket.decision_reason ?? ticket.status_reason ?? '').trim();
      const auto = ticket.decided_by?.startsWith('service:') ?? false;
      const where = auto ? null : decidedWhere(ticket);
      if (why) {
        if (auto) return t('Rejected automatically: {why}. Nothing was sent.', { why });
        return where
          ? t('Rejected by you {where}: {why}. Nothing was sent.', { where, why })
          : t('Rejected by you: {why}. Nothing was sent.', { why });
      }
      if (auto) return t('Rejected automatically: no reason given. Nothing was sent.');
      return where
        ? t('Rejected by you {where}: no reason given. Nothing was sent.', { where })
        : t('Rejected by you: no reason given. Nothing was sent.');
    }
    case 'failed':
      return ticket.status_reason
        ? t('Refused by the broker: {why}', { why: brokerWords(ticket.status_reason) })
        : t('Refused by the broker. No reason came back.');
    default:
      return ticket.status_reason || null;
  }
}

/** "in Telegram", "on the server": where a person decided, when not the console. */
function decidedWhere(ticket: Pick<TicketView, 'decided_source'>): string | null {
  return haltSourceText(ticket.decided_source ?? null);
}
