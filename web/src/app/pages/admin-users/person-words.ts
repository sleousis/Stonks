import type { ConnectionStateView, PersonProblemView, PersonView } from '../../api/models';
import { formatAgo, formatDate } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import type { PillTone } from '../../shared/ui/status-pill';
import { roleLabel } from './roles';

export type FixAction = NonNullable<PersonProblemView['action']>;

/** The button of each fix an admin can start from a problem. */
export const FIX_LABEL: Readonly<Record<FixAction, string>> = {
  enable: msg('Enable'),
  approve: msg('Approve'),
  resend_confirmation: msg('Send the email again'),
  resend_invite: msg('Send a new invite'),
  unlock: msg('Unlock'),
  send_test: msg('Send a test'),
};

export const LEVEL: Readonly<
  Record<PersonProblemView['level'], { label: string; status: string; tone: PillTone }>
> = {
  blocked: { label: msg('Cannot sign in'), status: 'error', tone: 'negative' },
  warning: { label: msg('To fix'), status: 'warn', tone: 'warn' },
  note: { label: msg('Good to know'), status: 'optional', tone: 'neutral' },
};

export const CONNECTION: Readonly<
  Record<ConnectionStateView['state'], { label: string; status: string; tone: PillTone }>
> = {
  working: { label: msg('Working'), status: 'ok', tone: 'positive' },
  not_finished: { label: msg('Not finished'), status: 'waiting', tone: 'neutral' },
  failing: { label: msg('Last update failed'), status: 'warn', tone: 'warn' },
  sign_in_expired: { label: msg('Sign-in expired'), status: 'error', tone: 'negative' },
};

/** "Trader. Joined 2026-09-01, last signed in 2h ago." */
export function personLine(p: PersonView): string {
  const joined = formatDate(p.created_at);
  return p.last_login_at
    ? t('{role}. Joined {day}, last signed in {ago}.', {
        role: roleLabel(p.role),
        day: joined,
        ago: formatAgo(p.last_login_at),
      })
    : t('{role}. Joined {day}, never signed in.', { role: roleLabel(p.role), day: joined });
}

/** Devices on a channel: "2 devices", or words when there is none. */
export function targetsText(n: number): string {
  if (n === 0) return t('Not turned on');
  return n === 1 ? t('1 device or address') : t('{n} devices or addresses', { n });
}
