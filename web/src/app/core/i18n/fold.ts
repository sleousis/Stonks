/**
 * Text as people type it in a search box: lower case, no accents, and one
 * sigma, so "μερισμα" finds "Μέρισμα", "ΤΙΜΕΣ" finds "τιμές" and "nestle"
 * finds "Nestlé". Every search and filter in the console compares folded
 * text (REQ-QUAL-I18N-10); `scripts/check-search-fold.mjs` keeps it so.
 */
export function fold(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().replaceAll('ς', 'σ');
}

/** True when one of `texts` holds what was typed. An empty search finds all. */
export function foldedMatch(
  query: string,
  ...texts: readonly (string | null | undefined)[]
): boolean {
  const q = fold(query.trim());
  return !q || texts.some((text) => !!text && fold(text).includes(q));
}
