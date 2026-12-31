import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';

import { LabService } from '../../api/lab.service';
import type { ForecasterInfo } from '../../api/models';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { PageHeader } from '../../shared/ui/page-header';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { LabNav } from './lab-nav';
import { forecasterReads, forecasterState } from './forecasters';

const COLUMNS: readonly TableColumn<ForecasterInfo>[] = [
  { key: 'name', label: msg('Model'), mobile: 'title', help: false, hoist: 'never' },
  {
    key: 'state',
    label: msg('On this server'),
    format: 'status',
    value: (f) => forecasterState(f).key,
    status: (f) => {
      const s = forecasterState(f);
      return { word: s.word, tone: s.tone };
    },
    mobile: 'inline',
    help: false,
    hoist: 'never',
  },
  {
    key: 'inputs',
    label: msg('Reads'),
    value: (f) => forecasterReads(f.inputs),
    help: false,
  },
  {
    key: 'cutoff',
    label: msg('May have seen prices up to'),
    format: 'date',
    missing: msg('Learns from your data only'),
    keepEmpty: () => true,
    help: false,
  },
  {
    key: 'licence',
    label: msg('Licence'),
    missing: msg('No weights'),
    keepEmpty: () => true,
    help: false,
  },
  {
    key: 'description',
    label: msg('What it is'),
    priority: 3,
    wrap: true,
    help: false,
    group: msg('About'),
  },
  {
    key: 'install_hint',
    label: msg('To install'),
    priority: 3,
    wrap: true,
    help: false,
    group: msg('About'),
  },
];

/**
 * The forecasting models a lab run can name (REQ-ADV-FCAST-12): what each
 * reads, its licence, the last day it may have seen and whether it can run
 * on this server. Read only: nothing loads or downloads.
 */
@Component({
  selector: 'app-forecasters-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PageHeader, LabNav, DataTable, ErrorState, LoadingState],
  template: `
    <app-page-header [title]="'Lab' | t" [description]="description | t" />
    <app-lab-nav />

    <section class="panel" aria-labelledby="forecasters-title">
      <div class="panel-head">
        <h2 id="forecasters-title">
          {{ 'Forecasting models' | t }}
          @if (models.hasValue()) {
            <span class="count num"
              >{{ models.value().length }}
              <span class="visually-hidden">{{ 'models' | t }}</span></span
            >
          }
        </h2>
      </div>
      <div class="panel-body">
        <p class="lead">
          {{
            'A forecasting strategy asks one of these models for the next closing prices. A model trained on outside prices is only tested on days after the last one it may have seen.'
              | t
          }}
        </p>
        @if (models.error(); as err) {
          <app-error-state
            [title]="'Could not load the forecasting models' | t"
            [error]="err"
            (retry)="models.reload()"
          />
        } @else if (!models.hasValue()) {
          <app-loading-state [label]="'Loading the forecasting models' | t" [rows]="6" />
        } @else {
          @if (notReady() === 1) {
            <p class="note">
              {{
                'One model cannot run on this server yet. Open its row to see how to install it.'
                  | t
              }}
            </p>
          } @else if (notReady() > 1) {
            <p class="note">
              {{
                '{n} models cannot run on this server yet. Open a row to see how to install each.'
                  | t: { n: notReady() }
              }}
            </p>
          }
          <app-data-table
            urlKey="models"
            [caption]="'Forecasting models' | t"
            [rows]="models.value()"
            [columns]="columns"
            [rowKey]="key"
            density="compact"
            [filter]="'off'"
          />
        }
      </div>
    </section>
  `,
  styleUrl: './ledger.page.scss',
  styles: `
    .note {
      margin: 0 0 var(--space-4);
      color: var(--muted);
      max-width: var(--measure);
    }
  `,
})
export class ForecastersPage {
  protected readonly description = msg(
    'The models a forecasting strategy can use, and which of them run here.',
  );
  private readonly lab = inject(LabService);

  protected readonly models = resource({ loader: () => this.lab.forecasters() });
  protected readonly columns = COLUMNS;
  protected readonly key = (f: ForecasterInfo) => f.name;
  protected readonly notReady = computed(() =>
    this.models.hasValue()
      ? this.models.value().filter((f) => forecasterState(f).key !== 'ready').length
      : 0,
  );
}
