/**
 * The fix a failed lab run's data check names (REQ-LAB-UI-10): missing bars
 * are fetched first (`ensure_data`), and an unknown universe is picked again
 * on the Universes page. Read from the error the server wrote: a preflight
 * failure lists each issue as "- [code] message", and a refusal before the
 * job says to "turn on ensure_data".
 */
export type PreflightFix = 'fetch' | 'universes';

const UNKNOWN_UNIVERSE = /\[unknown_universe\]|\bno universe '/;
const MISSING_BARS = /\[(?:no_data|missing_data)\]|turn on ensure_data/;

export function preflightFix(error: string | null | undefined): PreflightFix | null {
  if (!error) return null;
  // A missing universe first: fetching prices cannot fix it.
  if (UNKNOWN_UNIVERSE.test(error)) return 'universes';
  if (MISSING_BARS.test(error)) return 'fetch';
  return null;
}
