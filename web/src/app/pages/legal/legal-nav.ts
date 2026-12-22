import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { LEGAL_LINKS } from './legal-links';

/** The other notices and the contact page, and the way back, under each of them. */
@Component({
  selector: 'app-legal-nav',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  template: `
    <nav class="links" [attr.aria-label]="'Other notices' | t">
      @for (l of others(); track l.path) {
        <a class="text-link" [routerLink]="['/legal', l.path]">{{ l.label | t }}</a>
      }
      <a class="text-link quiet" routerLink="/landing">{{ 'Back to Stonks' | t }}</a>
    </nav>
  `,
  styles: `
    :host {
      display: block;
    }
  `,
})
export class LegalNav {
  /** The page shown now, left out of the list. */
  readonly current = input.required<string>();
  protected readonly others = computed(() => LEGAL_LINKS.filter((l) => l.path !== this.current()));
}
