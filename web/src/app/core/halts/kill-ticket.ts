import type { ConfirmTicket } from '../confirm/confirm.service';
import { t } from '../i18n/translate';

/** What a kill switch stops, for tickets and the halts table (UX-66: "New buys", not "Buys only"). */
export function killStopsText(buysOnly: boolean): string {
  return buysOnly ? t('New buys') : t('All new orders');
}

export interface KillTicketInput {
  /** Who it covers, in trader words ("Portfolio Main book", "Your portfolios"). */
  scopeText: string;
  buysOnly: boolean;
  reason: string;
  /** Any covered portfolio trades real money. */
  live: boolean;
}

/**
 * The kill switch as an order ticket (UX-01, UX-51), named "Stop trading"
 * as the vocabulary says: who it covers, what stops, what still goes out and
 * why, with the PAPER or LIVE stamp. The one Stop trading sheet shows it.
 */
export function killTicket(k: KillTicketInput): ConfirmTicket {
  return {
    kind: t('Stop trading'),
    live: k.live,
    lines: [
      { label: t('Scope'), value: k.scopeText },
      { label: t('Stops'), value: killStopsText(k.buysOnly) },
      {
        label: t('Still goes out'),
        value: k.buysOnly ? t('Sells and exits') : t('Nothing new'),
      },
      { label: t('Reason'), value: k.reason.trim() || t('None given'), text: true },
    ],
  };
}
