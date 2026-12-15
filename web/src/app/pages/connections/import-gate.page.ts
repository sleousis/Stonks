import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { SessionService } from '../../core/auth/session.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState } from '../../shared/ui/states';
import { StatementImportPage } from './statement-import.page';

/**
 * The CSV import, or a plain page in its place for someone who may not
 * import (REQ-BOOKS-ROLE-2): no file field or button that would only fail.
 */
@Component({
  selector: 'app-import-gate-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, EmptyState, PageHeader, PermissionNote, StatementImportPage, TranslatePipe],
  template: `
    @if (canImport()) {
      <app-statement-import-page [preset]="preset()" />
    } @else {
      <app-page-header
        [title]="'Import a CSV statement' | t"
        [description]="'Trades, dividends and cash flows from the CSV file a broker exports.' | t"
        backPath="/connections"
        [backLabel]="'Broker connections' | t"
      />
      <app-empty-state
        [title]="'Importing needs a trader account' | t"
        [message]="
          'Your account can read everything already imported. An admin can change what it may do.'
            | t
        "
      >
        <a class="btn" routerLink="/insights">{{ 'Open the portfolio overview' | t }}</a>
        <app-permission-note permission="portfolio.manage" instead />
      </app-empty-state>
    }
  `,
})
export class ImportGatePage {
  /** `?preset=` from the Broker connections page, handed on to the import. */
  readonly preset = input<string>();
  private readonly session = inject(SessionService);
  protected readonly canImport = computed(() => this.session.can('portfolio.manage'));
}
