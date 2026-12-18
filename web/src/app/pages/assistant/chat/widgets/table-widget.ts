import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { Widget } from '../../../../api/assistant-events';
import { formatMoney, formatNumber, formatPercent } from '../../../../core/format/format';
import { MdTable } from '../../../../shared/markdown/md-table';
import type { MdCell } from '../../../../shared/markdown/markdown-renderer';
import { escapeHtml } from '../../../../shared/markdown/sanitize';
import { asPnl, asTable, type Cell } from './widget-data';
import { WIDGET_STYLES } from './widget-styles';
import { msg, t } from '../../../../core/i18n/translate';

/** Column words of a positions widget, keyed by the server's field (CHAT-GENUI-2). */
const POSITION_HEADS: Record<string, string> = {
  ticker: msg('Ticker'),
  quantity: msg('Quantity'),
  price: msg('Price'),
  market_value: msg('Market value'),
  weight: msg('Weight'),
  unrealized_pnl: msg('Unrealized P&L'),
};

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
    return w.kind === 'positions'
      ? t('Positions')
      : w.kind === 'pnl'
        ? t('Profit and loss')
        : t('Table');
  });
  protected readonly table = computed(() => {
    const w = this.widget();
    if (w.kind === 'pnl') {
      const p = asPnl(w.data);
      if (!p) return null;
      return {
        head: [
          cell(t('Item')),
          cell(p.currency ? t('Value ({currency})', { currency: p.currency }) : t('Value')),
        ],
        rows: p.items.map((i) => {
          const text = p.currency
            ? formatMoney(i.value, { currency: p.currency, signed: true })
            : formatNumber(i.value);
          return [cell(i.label), { html: escapeHtml(text), text }];
        }),
      };
    }
    const table = asTable(w.data);
    if (!table) return null;
    if (w.kind !== 'positions')
      return { head: table.columns.map((c) => cell(c)), rows: table.rows.map((r) => r.map(cell)) };
    const weight = table.columns.indexOf('weight');
    return {
      head: table.columns.map((c) => cell(POSITION_HEADS[c] ? t(POSITION_HEADS[c]) : c)),
      rows: table.rows.map((r) =>
        r.map((v, i) => {
          if (i !== weight || typeof v !== 'number') return cell(v);
          const text = formatPercent(v);
          return { html: escapeHtml(text), text };
        }),
      ),
    };
  });
}

export function acceptsTable(w: Widget): boolean {
  return w.kind === 'pnl' ? asPnl(w.data) !== null : asTable(w.data) !== null;
}
