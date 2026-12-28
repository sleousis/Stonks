import type { ForecasterInfo } from '../../api/models';
import { t } from '../../core/i18n/translate';
import type { PillTone } from '../../shared/ui/status-pill';

export type ForecasterStateKey = 'ready' | 'not_installed' | 'no_weights';

export interface ForecasterState {
  key: ForecasterStateKey;
  word: string;
  tone: PillTone;
}

/** Whether a model can run on this server, in plain words. */
export function forecasterState(f: ForecasterInfo): ForecasterState {
  if (!f.installed) return { key: 'not_installed', word: t('Not installed'), tone: 'neutral' };
  if (f.weights_cached === false) {
    return { key: 'no_weights', word: t('Not downloaded'), tone: 'warn' };
  }
  return { key: 'ready', word: t('Ready'), tone: 'positive' };
}

/** What a model reads: one price series, or the whole candle. */
export function forecasterReads(inputs: ForecasterInfo['inputs']): string {
  return inputs === 'ohlcv' ? t('Full candles and volume') : t('Closing prices');
}
