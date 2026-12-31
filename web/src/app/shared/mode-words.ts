import { t } from '../core/i18n/translate';

/**
 * The paper stamp's word for a portfolio stage: "BROKER PAPER" at the
 * broker's paper account, else "PAPER" (Practice too: Stonks fills it).
 * Real money is always "LIVE".
 */
export function paperStampLabel(stage: string | null | undefined): string {
  return stage === 'broker_paper' ? t('BROKER PAPER') : t('PAPER');
}

/** How a portfolio reads next to its name in a list: "live", "broker paper" or nothing. */
export function portfolioModeNote(p: { trading: string; live_stage?: string | null }): string {
  if (p.trading === 'live') return ` (${t('live')})`;
  if (p.live_stage === 'exchange_practice') return ` (${t('practice')})`;
  return p.live_stage === 'broker_paper' ? ` (${t('broker paper')})` : '';
}
