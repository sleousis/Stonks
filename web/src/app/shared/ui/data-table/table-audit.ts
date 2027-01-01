// check-i18n: skip file (a spec helper)
// Test helper for page specs: checks a rendered table against the table
// bar (docs: the table pattern). Every table fix adds one assertion:
//
//   expect(auditTable(fixture.nativeElement)).toEqual([]);
//
// check-i18n: skip file (a spec helper, nobody reads it in the app)
//
// Returns one plain sentence per problem, so a failing spec says what to fix.

const LONG_CELL = 80;
const MIN_ROWS = 3;
const DEFAULT_EMPTY = ['No rows to show.'];

function text(el: Element | null | undefined): string {
  return (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

/** The text a cell shows, without the screen-reader-only extras. */
function visibleText(el: Element): string {
  const clone = el.cloneNode(true) as Element;
  clone.querySelectorAll('.visually-hidden').forEach((n) => n.remove());
  return text(clone);
}

/** Audit every table under `root`. Pass `{ table: 'Caption' }` to audit one. */
export function auditTable(root: Element, opts: { table?: string } = {}): string[] {
  const problems: string[] = [];
  const tables = [...root.querySelectorAll('table')].filter(
    (t) => !opts.table || text(t.querySelector('caption')) === opts.table,
  );
  if (!tables.length && opts.table) problems.push(`No table with the caption "${opts.table}".`);
  for (const table of tables) {
    const name = text(table.querySelector('caption')) || 'A table';
    if (!table.querySelector('caption')) problems.push(`${name} has no caption.`);
    const headers = [...table.querySelectorAll('thead th')];
    headers.forEach((th, i) => {
      if (!text(th)) problems.push(`${name}: header ${i + 1} has no text.`);
    });
    const rows = [...table.querySelectorAll('tbody tr')].filter(
      (tr) =>
        !tr.classList.contains('detail-row') &&
        !tr.classList.contains('empty-row') &&
        !tr.classList.contains('skeleton') &&
        !tr.classList.contains('visually-hidden'),
    );
    for (const tr of rows) {
      for (const td of tr.querySelectorAll(':scope > td')) {
        const t = visibleText(td);
        if (t.length > LONG_CELL) {
          problems.push(`${name}: a cell holds ${t.length} characters: "${t.slice(0, 40)}...".`);
        }
      }
    }
    if (rows.length >= MIN_ROWS) {
      const width = Math.max(...rows.map((tr) => tr.querySelectorAll(':scope > td').length));
      for (let c = 0; c < width; c++) {
        const cells = rows.map((tr) => tr.querySelectorAll(':scope > td')[c]);
        if (cells.some((td) => !td) || cells[0].classList.contains('toggle-cell')) continue;
        // A status, a count or a decision column stays even when every row
        // agrees: its sameness is news (the table marks it `data-steady`).
        if (headers[c]?.hasAttribute('data-steady')) continue;
        const values = cells.map(visibleText);
        // Icon actions name their row for screen readers: not a repeat.
        const named = cells.every((td) => {
          const a = td.querySelector('a[aria-label], button[aria-label]');
          return a && !visibleText(td);
        });
        if (named) continue;
        const label = text(headers[c]) || `column ${c + 1}`;
        const links = cells.map((td) => td.querySelector('a, button'));
        const onlyAction = links.every((a, i) => a && text(a) === values[i]);
        if (onlyAction && new Set(values).size === 1) {
          problems.push(`${name}: every row has the same action "${values[0]}" in ${label}.`);
        } else if (new Set(values).size === 1) {
          problems.push(`${name}: ${label} is "${values[0]}" in every row.`);
        }
      }
    }
    // Every Details button names its own row: a screen reader lists them.
    const names = [...table.querySelectorAll('button.row-toggle')].map(
      (b) => b.getAttribute('aria-label') ?? '',
    );
    const seen = new Set<string>();
    for (const n of names) {
      if (seen.has(n)) problems.push(`${name}: two Details buttons read "${n}".`);
      seen.add(n);
    }
    const empty = text(table.querySelector('.empty-row'));
    if (DEFAULT_EMPTY.includes(empty)) problems.push(`${name}: the empty message is the default.`);
  }
  return problems;
}
