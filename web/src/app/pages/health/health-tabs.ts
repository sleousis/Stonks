import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';

import { SessionService } from '../../core/auth/session.service';
import { msg } from '../../core/i18n/translate';
import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';

/**
 * The Dashboard's views: Overview (the checks) and Platform (what the app
 * runs on). Platform shows only to people who may read it (platform.read);
 * with one view left there is no tab bar.
 */
@Component({
  selector: 'app-health-tabs',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PageTabs],
  template: `
    @if (tabs().length > 1) {
      <app-page-tabs label="Dashboard views" [tabs]="tabs()" />
    }
  `,
})
export class HealthTabs {
  private readonly session = inject(SessionService);

  protected readonly tabs = computed<PageTab[]>(() => [
    { label: msg('Overview'), path: '/health' },
    ...(this.session.can('platform.read')
      ? [{ label: msg('Platform'), path: '/health/platform' }]
      : []),
  ]);
}
