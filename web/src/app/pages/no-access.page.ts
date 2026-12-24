import { Location } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { POLICY, type Permission } from '../core/auth/permissions';
import { SessionService } from '../core/auth/session.service';
import { msg, t } from '../core/i18n/translate';
import { TranslatePipe } from '../core/i18n/translate.pipe';
import { PageHeader } from '../shared/ui/page-header';
import { EmptyState } from '../shared/ui/states';

const ROLE_WORDS: Record<string, string> = {
  viewer: msg('viewers'),
  trader: msg('traders'),
  admin: msg('admins'),
};

const ROLE_NAME: Record<string, string> = {
  viewer: msg('viewer'),
  trader: msg('trader'),
  admin: msg('admin'),
  deputy: msg('deputy'),
};

/**
 * Who may open the page that was refused, in words: "admins", "traders and
 * admins". A guard can name the permission it checked in the navigation
 * state (`{ needs: 'lab.run' }`); without one the page was an admin page,
 * the only kind that sends people here today.
 */
export function whoMayOpen(needs: unknown): string {
  const rule = typeof needs === 'string' ? POLICY[needs as Permission] : undefined;
  // A deputy has one page of their own and never opens another, so the
  // deputy is not named here (REQ-OPS-ABS-2).
  const who = rule ? rule.roles.filter((r) => r !== 'deputy') : [];
  const roles = (who.length ? who.map((r) => ROLE_WORDS[r] ?? r) : ['admins']).map((r) => t(r));
  return roles.length > 1
    ? t('{some} and {last}', { some: roles.slice(0, -1).join(', '), last: roles.at(-1) ?? '' })
    : (roles[0] ?? t('admins'));
}

/**
 * The one page anyone sees when they open a page their role may not use
 * (m10, F83). It names who may open it, the address that was asked for
 * (not /no-access) and, for someone who is not an admin, who to ask.
 */
@Component({
  selector: 'app-no-access-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PageHeader, RouterLink, EmptyState, TranslatePipe],
  template: `
    <app-page-header [title]="'No access' | t" [description]="standfirst()" />
    <section class="page-section">
      @if (address) {
        <p class="address">
          <span class="address-label">{{ 'Address' | t }}</span>
          <code class="num">{{ address }}</code>
        </p>
      }
      <app-empty-state [title]="heading()" [message]="message()">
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
export class NoAccessPage {
  private readonly location = inject(Location);
  private readonly router = inject(Router);
  private readonly session = inject(SessionService);

  /**
   * The navigation that was refused: the guard's redirect starts a new
   * navigation, so the address asked for is on the one before it.
   */
  private readonly refused = (() => {
    const nav = this.router.currentNavigation();
    return nav?.previousNavigation ?? nav;
  })();

  /**
   * The address the person asked for. The redirect skips the address bar,
   * so the bar usually holds it too; a page opened in-app leaves the bar on
   * the page before, so the refused navigation wins.
   */
  protected readonly address = (() => {
    const asked = this.refused?.initialUrl;
    const fromNav = asked ? this.router.serializeUrl(asked) : null;
    if (fromNav && fromNav !== '/no-access') return fromNav;
    const path = this.location.path();
    return path && path !== '/no-access' ? path : null;
  })();

  private readonly needs: unknown =
    this.router.currentNavigation()?.extras.state?.['needs'] ??
    this.refused?.extras.state?.['needs'];

  /** Who may open it; an admin refused here has a stale session, not the wrong role. */
  protected readonly heading = computed(() =>
    this.session.role() === 'admin'
      ? t('This page did not open.')
      : t('This page is for {who}.', { who: whoMayOpen(this.needs) }),
  );

  /** A page in this app came before this one (not a fresh tab or a pasted link). */
  protected readonly canGoBack = this.router.lastSuccessfulNavigation() !== null;

  protected readonly standfirst = computed(() =>
    this.session.role() === 'admin'
      ? t('Your session could not confirm your role.')
      : this.session.role()
        ? t('Your role cannot open this page.')
        : t('This page needs a different role.'),
  );

  protected readonly message = computed(() => {
    const role = this.session.role();
    if (role === 'admin') {
      // An admin refused here means the session is out of date, not the role.
      return t('You are signed in as an admin. Reload the page, or sign out and in again.');
    }
    const ask = t('Ask your admin if you need what it shows.');
    return role
      ? `${t('You are signed in as a {role}.', { role: t(ROLE_NAME[role] ?? role) })} ${ask}`
      : ask;
  });

  protected back(): void {
    this.location.back();
  }
}
