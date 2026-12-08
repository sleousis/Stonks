import type { HaltView } from '../../api/models';
import { msg } from '../../core/i18n/translate';
import { killStopsText } from '../../core/halts/kill-ticket';

export const HALT_KIND_LABEL: Record<HaltView['kind'], string> = {
  kill: msg('Stop trading'),
  day_loss: msg('Daily loss'),
  month_loss: msg('Monthly loss'),
  week_loss: msg('Weekly loss'),
  drawdown: msg('Drawdown'),
  operational: msg('Operational'),
  runaway: msg('Runaway orders'),
  broker_drift: msg('Broker drift'),
  intraday_loss: msg('Intraday loss'),
};

/** "Stops: New buys", never "Buys only", which reads as "only buys allowed" (UX-66). */
export const HALT_STOPS_LABEL: Record<HaltView['halt'], string> = {
  all: killStopsText(false),
  buys: killStopsText(true),
};

/** What ends a halt of this kind, for the action column. */
export function haltAction(h: HaltView): 'resume' | 'clear' {
  return h.kind === 'kill' ? 'resume' : 'clear';
}
