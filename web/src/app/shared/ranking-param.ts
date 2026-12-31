import { t } from '../core/i18n/translate';

/** How a strategy holds a ranking: the whole ranking, written out. */
const FROZEN = 'ranking:';

/**
 * A strategy keeps the ranking it was tested with whole, as text that starts
 * with `ranking:`. A person reads its name and version instead
 * ("Trend and value, version 3"). Null for any other value.
 */
export function rankingParam(value: unknown): string | null {
  if (typeof value !== 'string' || !value.startsWith(FROZEN)) return null;
  try {
    const held = JSON.parse(value.slice(FROZEN.length)) as { name?: unknown; version?: unknown };
    if (typeof held.name !== 'string' || typeof held.version !== 'number') return t('A ranking');
    return t('{name}, version {n}', { name: held.name, n: held.version });
  } catch {
    return t('A ranking');
  }
}
