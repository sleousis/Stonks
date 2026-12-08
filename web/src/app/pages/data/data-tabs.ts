import { ChangeDetectionStrategy, Component, computed } from '@angular/core';

import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** The views under System > Data: prices, the in-app backfill and data quality. */
export const DATA_TABS: readonly PageTab[] = [
  { path: '/data', label: msg('Prices'), exact: true },
  { path: '/data/backfill', label: msg('Backfill'), exact: true },
  { path: '/ops/data-quality', label: msg('Data quality'), exact: true },
];

/** The tab row of System > Data, in the console's one tab style (M4). */
@Component({
  selector: 'app-data-tabs',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PageTabs],
  template: `<app-page-tabs [label]="'Data views' | t" [tabs]="tabs()" />`,
  styles: `
    :host {
      display: block;
      min-width: 0;
      margin-bottom: var(--space-5);
    }
  `,
})
export class DataTabs {
  /** Labels in the console language (the tab row shows them as given). */
  protected readonly tabs = computed(() =>
    DATA_TABS.map((tab) => ({ ...tab, label: t(tab.label) })),
  );
}
