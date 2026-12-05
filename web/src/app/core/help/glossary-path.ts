// The glossary's address on its own, so the shell can link to it without
// pulling the whole glossary (about 33 kB) into the first download.

/** The in-app glossary page. Each term has an anchor named after its key. */
export const GLOSSARY_PATH = '/help/glossary';

/** `/help/glossary#max_drawdown`, or the page itself without a key. */
export function glossaryUrl(key?: string): string {
  return key ? `${GLOSSARY_PATH}#${key}` : GLOSSARY_PATH;
}
