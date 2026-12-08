import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  ViewEncapsulation,
  input,
  viewChild,
} from '@angular/core';

import { LanguageSwitch } from '../../core/i18n/language-switch';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BrandLockup } from '../../shared/ui/brand-mark';

/**
 * The ticket every signed-out page sits on (sign-up, confirm, waiting,
 * password, legal): the brand, then one sheet with a head (title and a
 * neutral door stamp) over a hairline, the page's own content, and one
 * quiet line below, with the EN / ΕΛ language switch in the corner. It is
 * the sign-in ticket of /login and /landing, so a stranger moves between
 * these pages without the ground shifting.
 *
 * Styles are not encapsulated so they reach the projected forms; every
 * selector is scoped under `app-public-sheet`.
 */
@Component({
  selector: 'app-public-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  imports: [BrandLockup, LanguageSwitch, TranslatePipe],
  template: `
    <div class="ps-wrap">
      <app-language-switch class="ps-lang" />
      <a class="ps-brand" href="/landing" [attr.aria-label]="'Stonks home' | t">
        <app-brand-lockup [height]="24" />
      </a>
      <section class="ps-card" [class.ps-wide]="wide()" [attr.aria-labelledby]="headingId()">
        <header class="ps-head">
          <div>
            <h1 [id]="headingId()" #headingRef tabindex="-1">{{ heading() | t }}</h1>
            @if (subtitle()) {
              <p class="ps-sub">{{ subtitle() | t }}</p>
            }
          </div>
          <!-- A stamp that names the door, never PAPER or LIVE: nothing here moves money. -->
          <span class="door-stamp" aria-hidden="true">{{ stamp() | t }}</span>
        </header>
        <div class="ps-body">
          <ng-content />
        </div>
      </section>
      <div class="ps-foot">
        <ng-content select="[foot]" />
      </div>
    </div>
  `,
  styleUrl: './public-sheet.scss',
})
export class PublicSheet {
  readonly heading = input.required<string>();
  readonly subtitle = input<string>('');
  readonly stamp = input<string>(msg('Account'));
  readonly headingId = input<string>('page-title');
  /** A wider sheet for reading (the legal texts). */
  readonly wide = input(false);

  private readonly headingEl = viewChild.required<ElementRef<HTMLElement>>('headingRef');

  /** Land screen readers and keyboards on the heading after a step changes. */
  focusHeading(): void {
    this.headingEl().nativeElement.focus();
  }
}
