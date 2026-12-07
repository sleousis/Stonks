import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { Widget } from '../../../../api/assistant-events';
import { formatMoney, formatNumber } from '../../../../core/format/format';
import { MdTable } from '../../../../shared/markdown/md-table';
import type { MdCell } from '../../../../shared/markdown/markdown-renderer';
import { escapeHtml } from '../../../../shared/markdown/sanitize';
import { asPnl, asTable, type Cell } from './widget-data';
import { WIDGET_STYLES } from './widget-styles';

function cell(v: Cell): MdCell {
  const text = v === null ? '–' : typeof v === 'number' ? formatNumber(v) : v;
  return { html: escapeHtml(text), text };
}

/**
 * Tabular widgets: `table` and `positions` (CHAT-GENUI-2, CHAT-GENUI-4) and
 * `pnl`, all through the shared answer table (real th and scope, sticky first
 * column, stacked rows on phones).
 */
@Component({
  selector: 'app-table-widget',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [MdTable],
  template: `
    @if (table(); as t) {
      <app-md-table [head]="t.head" [rows]="t.rows" [caption]="caption()" />
    }
  `,
  styles: WIDGET_STYLES,
})
export class TableWidget {
  readonly widget = input.required<Widget>();
  protected readonly caption = computed(() => {
    const w = this.widget();
    return w.kind === 'positions' ? 'Positions' : w.kind === 'pnl' ? 'Profit and loss' : 'Table';
  });
  protected readonly table = computed(() => {
    const w = this.widget();
    if (w.kind === 'pnl') {
      const p = asPnl(w.data);
      if (!p) return null;
      return {
        head: [cell('Item'), cell(p.currency ? `Value (${p.currency})` : 'Value')],
        rows: p.items.map((i) => {
          const text = p.currency
            ? formatMoney(i.value, { currency: p.currency, signed: true })
            : formatNumber(i.value);
          return [cell(i.label), { html: escapeHtml(text), text }];
        }),
      };
    }
    const t = asTable(w.data);
    if (!t) return null;
    return { head: t.columns.map((c) => cell(c)), rows: t.rows.map((r) => r.map(cell)) };
  });
}

export function acceptsTable(w: Widget): boolean {
  return w.kind === 'pnl' ? asPnl(w.data) !== null : asTable(w.data) !== null;
}
