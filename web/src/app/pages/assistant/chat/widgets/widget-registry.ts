import type { Type } from '@angular/core';

import type { Widget } from '../../../../api/assistant-events';
import { EmptyResult, acceptsEmpty } from './empty-result';
import { FlowSuggestionWidget, acceptsFlowSuggestion } from './flow-suggestion-widget';
import { PriceChartWidget, acceptsPriceChart } from './price-chart-widget';
import { RunCardWidget, acceptsRunCard } from './run-card-widget';
import { TableWidget, acceptsTable } from './table-widget';

/** One widget kind: the component that draws it and a check that its data fits. */
export interface WidgetEntry {
  component: Type<unknown>;
  accepts: (w: Widget) => boolean;
}

/**
 * The console's widget catalog (spec D15). A new widget is one new file plus
 * one line here; the server never sends code, only a kind and data
 * (CHAT-GENUI-16).
 */
export const WIDGETS: Readonly<Record<string, WidgetEntry>> = {
  price_chart: { component: PriceChartWidget, accepts: acceptsPriceChart },
  positions: { component: TableWidget, accepts: acceptsTable },
  pnl: { component: TableWidget, accepts: acceptsTable },
  table: { component: TableWidget, accepts: acceptsTable },
  run_card: { component: RunCardWidget, accepts: acceptsRunCard },
  flow_suggestion: { component: FlowSuggestionWidget, accepts: acceptsFlowSuggestion },
  empty: { component: EmptyResult, accepts: acceptsEmpty },
};

/** The entry for a widget, or null to fall back to its markdown (CHAT-GENUI-3). */
export function widgetEntry(w: Widget): WidgetEntry | null {
  const entry = Object.prototype.hasOwnProperty.call(WIDGETS, w.kind) ? WIDGETS[w.kind] : null;
  if (!entry) return null;
  try {
    return entry.accepts(w) ? entry : null;
  } catch {
    return null;
  }
}
