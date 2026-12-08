import type { TicketStatus, TicketView } from '../../api/tickets.service';
import { msg, t } from '../../core/i18n/translate';
import type { PillForm, PillTone } from '../../shared/ui/status-pill';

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

export function ticketStatusLook(status: string): TicketStatusLook {
  const look = LOOKS[status as TicketStatus];
  return look
    ? { ...look, label: t(look.label) }
    : { label: status, tone: 'neutral', form: 'lamp' };
}

/** Why a ticket waits for a person, in one plain sentence. */
export function holdWords(hold: TicketView['hold']): string | null {
  if (hold === 'approve_mode') return t('You approve each trade of this strategy.');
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

/** Who decided, in trader words: the system for auto books, else the person. */
export function deciderWords(actor: string | null | undefined): string {
  if (!actor) return '–';
  if (actor.startsWith('service:')) return t('Automatic');
  return t('You');
}

/** The rules that changed or checked the order, as short lines. */
export function ruleLines(ticket: TicketView): string[] {
  return ticket.rules
    .map((r) => {
      const rule = typeof r['rule'] === 'string' ? r['rule'].replace(/_/g, ' ') : 'rule';
      const reason = typeof r['reason'] === 'string' ? r['reason'] : '';
      return reason ? `${rule}: ${reason}` : rule;
    })
    .slice(0, 4);
}
