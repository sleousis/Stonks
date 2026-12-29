import type { ExchangeEntityView, ExchangeStateView } from '../../api/models';
import { formatDate, formatDateTime, wordsLocale } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import type { CheckListItem } from '../../shared/ui/check-list';

/** What the trader types when an exchange cannot be asked. The server checks it. */
export const WITHDRAWAL_OFF = 'WITHDRAWAL IS OFF';

/** "Ireland" for `IE`, in the console's language. */
export function countryName(code: string): string {
  return new Intl.DisplayNames([wordsLocale()], { type: 'region' }).of(code) ?? code;
}

/** Who the trader deals with at a crypto exchange (REQ-LEAD-COIN-7). */
export function exchangeCompany(e: ExchangeEntityView): string {
  return t(
    'You deal with {company}, licensed in {country} by {authority}. Compared with the EU list of licensed crypto firms on {day}.',
    {
      company: e.legal_entity,
      country: countryName(e.home_state),
      authority: e.authority,
      day: formatDate(e.checked_on),
    },
  );
}

/** What the exchange said the key may do, as one check. */
function keyCheck(s: ExchangeStateView, name: string): CheckListItem {
  const at = formatDateTime(s.key_checked_at);
  const row = { key: 'key', title: t('Your key cannot move money out') };
  if (s.key_outcome === 'withdraw' || (s.key_outcome === 'unanswered' && s.remove.length)) {
    return {
      ...row,
      state: 'failed',
      detail: t('Take this off the key at {name}: {permissions}.', {
        name,
        permissions: s.remove.join(', ') || t('withdrawal'),
      }),
    };
  }
  if (s.key_outcome === 'ok')
    return {
      ...row,
      state: 'passed',
      detail: t('{name} confirmed it on {day}.', { name, day: at }),
    };
  if (s.key_outcome === 'unanswered')
    return {
      ...row,
      state: 'not_run',
      label: t('No answer'),
      detail: t('{name} did not answer on {day}. Stonks asks again before the next order.', {
        name,
        day: at,
      }),
    };
  if (s.key_outcome === 'undocumented' || s.needs_confirmation) {
    return s.needs_confirmation
      ? {
          ...row,
          state: 'not_run',
          label: t('Needs you'),
          detail: t(
            'Stonks cannot ask {name} what a key may do. Look at the key there, then confirm it here.',
            { name },
          ),
        }
      : {
          ...row,
          state: 'passed',
          detail: t('You confirmed it on {day}.', { day: formatDateTime(s.confirmed_at) }),
        };
  }
  return { ...row, state: 'not_run', detail: t('Not checked yet.') };
}

/** Whether the company is still on the EU register, as one check. */
function registerCheck(s: ExchangeStateView): CheckListItem {
  const row = {
    key: 'register',
    title: t('{company} is on the EU list of licensed crypto firms', { company: s.legal_entity }),
  };
  const day = formatDateTime(s.register_checked_at);
  if (s.register_outcome === 'listed')
    return { ...row, state: 'passed', detail: t('Read on {day}.', { day }) };
  if (s.register_outcome === 'left')
    return {
      ...row,
      state: 'failed',
      detail: t('It was no longer there on {day}. You can still sell what you hold.', { day }),
    };
  if (s.register_outcome === 'unread')
    return {
      ...row,
      state: 'not_run',
      label: t('No answer'),
      detail: t(
        'The list could not be read on {day}. Stonks reads it again before a buy. Try Check again in a few minutes.',
        {
          day,
        },
      ),
    };
  return { ...row, state: 'not_run', detail: t('Stonks reads it before the first buy.') };
}

export function exchangeChecks(s: ExchangeStateView, name: string): CheckListItem[] {
  return [keyCheck(s, name), registerCheck(s)];
}

/** What is held because of a check, or null when nothing is. */
export function exchangeStop(s: ExchangeStateView): string | null {
  if (s.stopped === 'all')
    return t(
      'Stonks sends no new orders here until this is fixed. Open orders can still be cancelled.',
    );
  if (s.stopped === 'buys') return t('Stonks sends no new buys here. Sells still go out.');
  return null;
}
