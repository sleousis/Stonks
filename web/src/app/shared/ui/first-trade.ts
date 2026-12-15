import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { SessionService } from '../../core/auth/session.service';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PermissionNote } from './permission-note';
import { EmptyState } from './states';

/** Where a CSV statement is brought in. */
export const IMPORT_CSV_LINK = '/connections/import';

/**
 * The empty state of a page that fills in with the first trade
 * (REQ-BOOKS-JRN-27). It names the next step: follow a strategy, place an
 * order, or import a CSV. A viewer gets only the step a viewer may take.
 */
@Component({
  selector: 'app-first-trade',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, EmptyState, PermissionNote, TranslatePipe],
  template: `
    <app-empty-state [title]="title() | t" [message]="message()">
      <a routerLink="/strategies" class="btn btn-primary">{{ 'Follow a strategy' | t }}</a>
      @if (canManage()) {
        <a routerLink="/orders/new" class="btn">{{ 'Place an order' | t }}</a>
        <a [routerLink]="importLink" class="btn">{{ 'Import a CSV' | t }}</a>
      } @else {
        <app-permission-note permission="portfolio.manage" [action]="orderAction" />
      }
    </app-empty-state>
  `,
  styles: `
    :host {
      display: block;
    }
  `,
})
export class FirstTrade {
  private readonly session = inject(SessionService);
  readonly title = input(msg('No trades yet'));
  /** What this page shows once there is a trade, in one sentence. */
  readonly message = input.required<string>();
  protected readonly canManage = computed(() => this.session.can('portfolio.manage'));
  protected readonly orderAction = msg('Place an order');
  protected readonly importLink = IMPORT_CSV_LINK;
}
