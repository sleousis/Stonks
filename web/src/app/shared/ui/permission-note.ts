import {
  ChangeDetectionStrategy,
  Component,
  booleanAttribute,
  computed,
  inject,
  input,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { SessionService } from '../../core/auth/session.service';
import { type Permission, traderMay } from '../../core/auth/permissions';
import { TraderAccessService } from '../../core/auth/trader-access.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BusyButton } from './busy-button';

/**
 * A one-line reason next to an action the current user may not take
 * ("Admins only."). Renders nothing when the user has the permission, so a
 * page can place it right after the disabled or hidden control:
 *
 *   <button class="btn" [disabled]="!session.can('operations.run')">Run tick</button>
 *   <app-permission-note permission="operations.run" />
 *
 * `instead` is for a note that takes the button's place: it names the role
 * the action needs and says how to ask for it (REQ-LAB-ROLE-12).
 *
 *   @if (canRun()) { <button>Run</button> } @else {
 *     <app-permission-note permission="lab.run" instead />
 *   }
 *
 * `action` names a control that is hidden, since the line then stands alone.
 *
 * A viewer reads "Request trader access" after it when a trader could take
 * the action, or where their request stands (REQ-UX-ROLE-10).
 */
@Component({
  selector: 'app-permission-note',
  imports: [BusyButton, RouterLink, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (reason(); as r) {
      <div class="permission-note">
        <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
          <rect x="3.5" y="7" width="9" height="6.5" rx="1" fill="none" stroke="currentColor" />
          <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" fill="none" stroke="currentColor" />
        </svg>
        <span>
          @if (action(); as a) {
            {{ a | t }}:
          }
          {{ r | t }}</span
        >
        @if (traderWould()) {
          @if (access.canAsk()) {
            <button
              type="button"
              class="btn-link ask"
              [appBusy]="access.busy()"
              (click)="access.ask()"
            >
              {{ 'Request trader access' | t }}
            </button>
          } @else if (access.request(); as asked) {
            <a class="ask" routerLink="/profile" fragment="access">{{
              asked.status === 'declined'
                ? ('Your request was declined. See why' | t)
                : ('You asked for trader access' | t)
            }}</a>
          }
        }
      </div>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: contents;
    }
    .permission-note {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1);
      margin: var(--space-1) 0 0;
      font-size: var(--text-xs);
      color: var(--muted);
    }
    svg {
      flex: none;
    }
    .ask {
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      font-size: inherit;
      @include bp.phone {
        min-height: var(--touch-min);
      }
      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class PermissionNote {
  readonly permission = input.required<Permission>();
  readonly instead = input(false, { transform: booleanAttribute });
  /** The hidden action's name, marked with msg() by the caller. */
  readonly action = input<string | null>(null);
  private readonly session = inject(SessionService);
  protected readonly access = inject(TraderAccessService);
  protected readonly reason = computed(() =>
    this.instead()
      ? this.session.howToGet(this.permission())
      : this.session.whyNot(this.permission()),
  );
  /** A viewer is stopped by their role, and a trader would not be. */
  protected readonly traderWould = computed(
    () => this.access.applies() && traderMay(this.permission()),
  );
}
