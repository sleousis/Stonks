import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';
import { RouterLink } from '@angular/router';

import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { type ModelVersionView, ModelVersionsService } from '../../api/model-versions.service';
import { trainWindow, versionLook } from '../../shared/model-versions';
import { strategyDisplayName } from '../../shared/strategy-names';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { RetrainJob } from '../../shared/ui/retrain-job';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';

/**
 * Strategies > Model versions (`/strategies/models`, admins; was
 * `/ops/models`): every candidate that
 * runs as a test book and waits for a swap or a rejection, and a retrain
 * of every strategy that learns from data. Swaps happen on each strategy's
 * Model versions tab, next to its swap check.
 */
@Component({
  selector: 'app-models-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    TranslatePipe,
    RouterLink,
    PageHeader,
    DataTable,
    TableCell,
    RetrainJob,
    EmptyState,
    ErrorState,
    LoadingState,
  ],
  template: `
    <app-page-header
      [title]="'Model versions' | t"
      [description]="standfirst()"
      backPath="/strategies"
      [backLabel]="'Strategies' | t"
    />

    <div class="cols-facts">
      <section *appSection class="page-section" aria-labelledby="candidates-title">
        <div class="section-head">
          <h2 id="candidates-title">
            {{ 'Candidates' | t }}
            @if (candidates.hasValue()) {
              <span class="count num">{{ candidates.value().length }}</span>
            }
          </h2>
        </div>
        @if (candidates.error(); as err) {
          <app-error-state
            [title]="'Could not load the candidates' | t"
            [error]="err"
            (retry)="candidates.reload()"
          />
        } @else if (!candidates.hasValue()) {
          <app-loading-state [label]="'Loading candidates' | t" [rows]="3" />
        } @else if (candidates.value().length === 0) {
          <app-empty-state
            [title]="'No candidates' | t"
            [message]="
              'Each new version waits here until it is put in use or rejected. Only strategies that learn from data get new versions, so this stays empty while none of them is approved or on trial. Use Retrain all to retrain now.'
                | t
            "
          />
        } @else {
          <app-data-table
            urlKey="models"
            [caption]="'Candidate models, one per strategy' | t"
            [rows]="candidates.value()"
            [columns]="columns"
            [rowKey]="key"
          >
            <ng-template appCell="strategy" [appCellOf]="candidates.value()" let-v>
              <a
                [routerLink]="['/strategies', v.strategy_id]"
                [queryParams]="{ tab: 'versions' }"
                [attr.aria-label]="
                  'Review v{version} of {name}'
                    | t: { version: v.version, name: name(v.strategy_id) }
                "
                >{{ name(v.strategy_id) }}</a
              >
            </ng-template>
            <ng-template appCell="version" [appCellOf]="candidates.value()" let-v>
              <span class="num">v{{ v.version }}</span>
            </ng-template>
          </app-data-table>
        }
      </section>

      <section *appSection class="page-section" aria-labelledby="retrain-title">
        <div class="section-head">
          <h2 id="retrain-title">{{ 'Retrain' | t }}</h2>
        </div>
        <div class="retrain">
          <p class="note">
            {{
              'Retrains every strategy that learns from data on its latest data now, the same as the weekly run.'
                | t
            }}
          </p>
          <app-retrain-job [label]="'Retrain all' | t" (finished)="candidates.reload()" />
        </div>
      </section>
    </div>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .retrain {
      display: grid;
      gap: var(--space-4);
      padding-top: var(--space-4);
    }
    .note {
      margin: 0;
      max-width: var(--measure);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
  `,
})
export class ModelsPage {
  /** One sentence from the list: how many versions wait for a decision. */
  protected readonly standfirst = computed(() => {
    // The weekly retrain is said once, here (F139).
    const weekly = t('A retrain runs every Saturday.');
    const words = t('Each trades on its own test book until its author or an admin decides.');
    if (!this.candidates.hasValue()) {
      return `${t('New versions of strategies that learn from data.')} ${weekly}`;
    }
    const n = this.candidates.value().length;
    if (n === 0) return `${t('No new version waits for a decision.')} ${weekly}`;
    const waiting =
      n === 1
        ? t('1 new version waits for a decision.')
        : t('{n} new versions wait for a decision.', { n });
    return `${waiting} ${words} ${weekly}`;
  });

  private readonly api = inject(ModelVersionsService);

  protected readonly candidates = resource({ loader: () => this.api.candidates() });

  protected readonly columns: readonly TableColumn<ModelVersionView>[] = [
    {
      key: 'strategy',
      label: msg('Strategy'),
      mobile: 'title',
      value: (v) => strategyDisplayName(v.strategy_id),
    },
    { key: 'version', label: msg('Version'), value: (v) => v.version },
    { key: 'status', label: msg('Status'), value: (v) => versionLook(v.status).label, facet: true },
    { key: 'train', label: msg('Trained on'), value: (v) => trainWindow(v), sortable: false },
    { key: 'created_at', label: msg('Fitted'), format: 'date' },
  ];
  protected readonly key = (v: ModelVersionView) => `${v.strategy_id}@${v.version}`;
  protected readonly name = (id: string) => strategyDisplayName(id);
}
