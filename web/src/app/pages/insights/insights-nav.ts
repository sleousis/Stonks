import { ChangeDetectionStrategy, Component, computed } from '@angular/core';

import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** The insights screens, as links so each has its own address. */
export const INSIGHTS_SECTIONS = [
  { path: '/insights', label: msg('Overview'), exact: true },
  { path: '/insights/risk', label: msg('Risk'), exact: false },
  { path: '/insights/together', label: msg('What moves together'), exact: false },
  { path: '/insights/cash-flows', label: msg('Cash flows'), exact: false },
  { path: '/insights/report', label: msg('Period report'), exact: false },
  { path: '/insights/tax', label: msg('Tax'), exact: false },
  { path: '/insights/behaviour', label: msg('Behaviour'), exact: false },
  { path: '/insights/history', label: msg('Books history'), exact: false },
] as const;

/** The Insights screens in the console's one tab style (`<app-page-tabs>`, M4). */
@Component({
  selector: 'app-insights-nav',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PageTabs],
  template: `<app-page-tabs [label]="'Insights screens' | t" [tabs]="sections()" />`,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
  `,
})
export class InsightsNav {
  protected readonly sections = computed<readonly PageTab[]>(() =>
    INSIGHTS_SECTIONS.map((s) => ({ ...s, label: t(s.label) })),
  );
}
