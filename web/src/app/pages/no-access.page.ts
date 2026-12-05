import { Location } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { SessionService } from '../core/auth/session.service';
import { PageHeader } from '../shared/ui/page-header';
import { EmptyState } from '../shared/ui/states';

/**
 * The one page anyone sees when they open a page their role may not use
 * (m10). The address stays as it was, so a shared link still reads right;
 * the page shows it and the role that was missing.
 */
@Component({
  selector: 'app-no-access-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PageHeader, RouterLink, EmptyState],
  template: `
    <app-page-header title="No access" description="Your role cannot open this page." />
    <section class="page-section">
      @if (address) {
        <p class="address">
          <span class="address-label">Address</span>
          <code class="num">{{ address }}</code>
        </p>
      }
      <app-empty-state title="This page is for admins." [message]="message()" icon="pause">
        <div class="actions">
          <a routerLink="/" class="btn btn-primary">Go to Today</a>
          @if (canGoBack) {
            <button type="button" class="btn" (click)="back()">Go back</button>
          }
        </div>
      </app-empty-state>
    </section>
  `,
  styleUrl: './entry-state.scss',
})
export class NoAccessPage {
  private readonly location = inject(Location);
  private readonly session = inject(SessionService);
  /** The address the person asked for; the redirect keeps it in the bar. */
  protected readonly address = this.location.path() || null;
  /** A page in this app came before this one (not a fresh tab or a pasted link). */
  protected readonly canGoBack = inject(Router).lastSuccessfulNavigation() !== null;

  protected readonly message = computed(() => {
    const role = this.session.role();
    const who = role ? `You are signed in as ${role === 'admin' ? 'an' : 'a'} ${role}. ` : '';
    return `${who}Ask your admin if you need what it shows.`;
  });

  protected back(): void {
    this.location.back();
  }
}
