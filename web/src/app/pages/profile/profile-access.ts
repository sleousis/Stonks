import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';

import { SessionService } from '../../core/auth/session.service';
import { TraderAccessService } from '../../core/auth/trader-access.service';
import { formatDate } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * Profile, Trader access (REQ-UX-ROLE-10): what a viewer may do, the button
 * that asks the admins for more, and where the request stands. A trader
 * whose request was granted reads when.
 */
@Component({
  selector: 'app-profile-access',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '(window:focus)': 'recheck()' },
  template: `
    @if (request(); as r) {
      <p class="state" role="status" [attr.data-status]="r.status">
        @switch (r.status) {
          @case ('sent') {
            <strong>{{ 'Sent' | t }}</strong>
            {{ 'You asked on {date}. An admin answers.' | t: { date: day(r.sent_at) } }}
          }
          @case ('declined') {
            <strong>{{ 'Declined' | t }}</strong>
            {{ 'An admin answered on {date}:' | t: { date: day(r.decided_at) } }}
            <q>{{ r.reason }}</q>
          }
          @case ('granted') {
            <strong>{{ 'Granted' | t }}</strong>
            {{ 'You can trade since {date}.' | t: { date: day(r.decided_at) } }}
          }
        }
      </p>
    }
    @if (viewer()) {
      <p class="muted">
        {{
          'As a viewer you see everything and follow strategies with paper money. Traders also place orders, test strategies and connect a broker. An admin decides.'
            | t
        }}
      </p>
      @if (access.canAsk()) {
        <button
          type="button"
          class="btn"
          [disabled]="access.busy()"
          [attr.aria-busy]="access.busy()"
          (click)="access.ask()"
        >
          {{ 'Request trader access' | t }}
        </button>
      } @else if (request(); as r) {
        <p class="muted">
          {{ 'You can ask again from {date}.' | t: { date: day(r.next_at) } }}
        </p>
      }
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-3);
      justify-items: start;
      min-width: 0;
    }
    p {
      max-width: 68ch;
      margin: 0;
      overflow-wrap: anywhere;
    }
  `,
})
export class ProfileAccess {
  private readonly session = inject(SessionService);
  protected readonly access = inject(TraderAccessService);
  protected readonly request = this.access.request;
  protected readonly viewer = computed(() => this.session.role() === 'viewer');

  constructor() {
    this.recheck();
  }

  /** An admin may have answered since this tab signed in, or was last looked at. */
  protected recheck(): void {
    if (this.request()?.status === 'sent') void this.session.recheckAccess();
  }

  protected day(value: string | null): string {
    return value ? formatDate(value) : '';
  }
}
