import { ChangeDetectionStrategy, Component } from '@angular/core';

import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';

/** The views under System > Data: prices, the in-app backfill and data quality. */
export const DATA_TABS: readonly PageTab[] = [
  { path: '/data', label: 'Prices', exact: true },
  { path: '/data/backfill', label: 'Backfill', exact: true },
  { path: '/ops/data-quality', label: 'Data quality', exact: true },
];

/** The tab row of System > Data, in the console's one tab style (M4). */
@Component({
  selector: 'app-data-tabs',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PageTabs],
  template: `<app-page-tabs label="Data views" [tabs]="tabs" />`,
  styles: `
    :host {
      display: block;
      min-width: 0;
      margin-bottom: var(--space-5);
    }
  `,
})
export class DataTabs {
  protected readonly tabs = DATA_TABS;
}
