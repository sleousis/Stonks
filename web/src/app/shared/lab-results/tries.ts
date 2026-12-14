import { formatNumber } from '../../core/format/format';
import { t } from '../../core/i18n/translate';

/** "1.2 (12 tries)": a score never stands without its try count (P2, REQ-LAB-LEDG-8). */
export function scoreWithTries(value: string, tries: number | null | undefined): string {
  if (tries == null) return t('{value} (tries not known)', { value });
  return tries === 1
    ? t('{value} (1 try)', { value })
    : t('{value} ({n} tries)', { value, n: formatNumber(tries, { digits: 0 }) });
}
