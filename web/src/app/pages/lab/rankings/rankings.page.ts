import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { RankingSystemView } from '../../../api/models';
import { RankingsService } from '../../../api/rankings.service';
import { SessionService } from '../../../core/auth/session.service';
import { msg } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { DataTable, TableCell, type TableColumn } from '../../../shared/ui/data-table/data-table';
import { PageHeader } from '../../../shared/ui/page-header';
import { PermissionNote } from '../../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../../shared/ui/states';
import { LabNav } from '../lab-nav';
import { NEW_RANKING } from './ranking-route';

/** Your rankings: weighted lists of factors that score every name (REQ-LEAD-RANK-17). */
@Component({
  selector: 'app-rankings-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    DataTable,
    EmptyState,
    ErrorState,
    LabNav,
    LoadingState,
    PageHeader,
    PermissionNote,
    RouterLink,
    TableCell,
    TranslatePipe,
  ],
  template: `
    <app-page-header
      [title]="'Rankings' | t"
      [description]="
        'Weigh a few factors into one score, see which names come first, then trade the best ones on paper.'
          | t
      "
    >
      @if (canEdit()) {
        <a actions class="btn btn-primary" [routerLink]="['/lab/rankings', newRoute]">{{
          'New ranking' | t
        }}</a>
      }
    </app-page-header>
    <app-lab-nav />

    <section class="panel" aria-labelledby="rankings-title">
      <div class="panel-head">
        <h2 id="rankings-title">{{ 'Your rankings' | t }}</h2>
      </div>
      <div class="panel-body">
        @if (list.error(); as err) {
          <app-error-state
            [title]="'Could not load your rankings' | t"
            [error]="err"
            (retry)="list.reload()"
          />
        } @else if (!list.hasValue()) {
          <app-loading-state [label]="'Loading your rankings' | t" [rows]="4" />
        } @else if (rows().length === 0) {
          <app-empty-state
            [title]="'No rankings yet' | t"
            [message]="
              'A ranking scores every name from 0 to 100 by the factors you pick. Make one, check who comes first, then test it as a strategy.'
                | t
            "
          >
            @if (!canEdit()) {
              <app-permission-note permission="lab.run" instead />
            }
          </app-empty-state>
        } @else {
          <app-data-table
            urlKey="rankings"
            [caption]="'Your rankings' | t"
            [rows]="rows()"
            [columns]="columns"
            [rowKey]="key"
            [hoist]="false"
            [initialSort]="{ key: 'updated_at', dir: 'desc' }"
          >
            <ng-template appCell="name" [appCellOf]="rows()" let-r>
              <a class="table-link cell-link" [routerLink]="['/lab/rankings', r.id]">{{
                r.name
              }}</a>
            </ng-template>
          </app-data-table>
        }
      </div>
    </section>
  `,
  styleUrl: '../ledger.page.scss',
})
export class RankingsPage {
  private readonly rankings = inject(RankingsService);
  private readonly session = inject(SessionService);

  protected readonly newRoute = NEW_RANKING;
  protected readonly canEdit = computed(() => this.session.can('lab.run'));
  protected readonly list = resource({ loader: () => this.rankings.list() });
  protected readonly rows = computed(() => (this.list.hasValue() ? this.list.value() : []));

  protected readonly key = (r: RankingSystemView) => r.id;
  protected readonly columns: TableColumn<RankingSystemView>[] = [
    { key: 'name', label: msg('Name'), mobile: 'title', help: false, wrap: true },
    { key: 'factor_count', label: msg('Factors'), format: 'integer', help: false },
    { key: 'version', label: msg('Version'), format: 'integer', help: false },
    {
      key: 'updated_at',
      label: msg('Last changed'),
      format: 'date',
      mobile: 'figure',
      help: false,
    },
  ];
}
