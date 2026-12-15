import { ChangeDetectionStrategy, Component, computed } from '@angular/core';
import { RouterLink } from '@angular/router';

import { zoneName } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * Names the zone every time on the page is in (REQ-QUAL-I18N-3), in the
 * footer of each page, with the way to change it.
 */
@Component({
  selector: 'app-zone-note',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  template: `<a routerLink="/profile" fragment="display">{{
    'Times are in {zone}' | t: { zone: zone() }
  }}</a>`,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    a {
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      color: inherit;
    }
    @include bp.coarse {
      a {
        min-height: 44px;
      }
    }
  `,
})
export class ZoneNote {
  protected readonly zone = computed(() => zoneName());
}
