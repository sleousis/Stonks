import { Location } from '@angular/common';
import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { TranslatePipe } from '../core/i18n/translate.pipe';
import { PageHeader } from '../shared/ui/page-header';
import { EmptyState } from '../shared/ui/states';

/**
 * Any address the console does not know: the address itself (so a typo is
 * easy to spot), what happened, and the ways back.
 */
@Component({
  selector: 'app-not-found-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PageHeader, RouterLink, EmptyState, TranslatePipe],
  template: `
    <app-page-header
      [title]="'Page not found' | t"
      [description]="
        'There is no page at this address. It may have moved, or the link has a typo.' | t
      "
    />
    <section class="page-section">
      @if (address) {
        <p class="address">
          <span class="address-label">{{ 'Address' | t }}</span>
          <code class="num">{{ address }}</code>
        </p>
      }
      <app-empty-state
        [title]="'Start again from Today' | t"
        [message]="'Today holds your portfolio, the strategies you follow and what runs next.' | t"
      >
        <div class="actions">
          <a routerLink="/" class="btn btn-primary">{{ 'Go to Today' | t }}</a>
          @if (canGoBack) {
            <button type="button" class="btn" (click)="back()">{{ 'Go back' | t }}</button>
          }
        </div>
      </app-empty-state>
    </section>
  `,
  styleUrl: './entry-state.scss',
})
export class NotFoundPage {
  private readonly location = inject(Location);
  /** The address as typed, for a quick look at a typo. */
  protected readonly address = this.location.path() || null;
  /** A page in this app came before this one (not a fresh tab or a pasted link). */
  protected readonly canGoBack = inject(Router).lastSuccessfulNavigation() !== null;

  protected back(): void {
    this.location.back();
  }
}
