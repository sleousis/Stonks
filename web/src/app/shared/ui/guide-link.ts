import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** The plain user guides in docs/guides (REQ-ADV-XC-13). */
export type Guide = 'options' | 'intraday' | 'forecasting';

const DOCS = 'https://github.com/sleousis/Stonks/blob/main/docs/guides/';

export function guideUrl(guide: Guide): string {
  return `${DOCS}${guide}.md`;
}

/**
 * A link to a feature's short user guide, opened in a new tab. Put it in a
 * page header's actions: `<app-guide-link actions guide="options" />`.
 */
@Component({
  selector: 'app-guide-link',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `<a class="btn btn-ghost" [href]="href()" target="_blank" rel="noopener">{{
    'Guide' | t
  }}</a>`,
})
export class GuideLink {
  readonly guide = input.required<Guide>();
  protected readonly href = computed(() => guideUrl(this.guide()));
}
