import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';

import type { CompanyRisk, TogetherView } from '../../../api/models';
import { formatDate, formatPercent } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import type { TableColumn } from '../../../shared/ui/data-table/table-types';
import { DataTable } from '../../../shared/ui/data-table/data-table';

/** Lines shown before "Show all". */
const FIRST = 10;

/** What one line is: a company, the rest of a fund, or many small ones. */
export function companyLabel(c: CompanyRisk): string {
  if (c.kind === 'rest_of_fund') return t('The rest of {fund}', { fund: c.ticker });
  if (c.kind === 'others') {
    return c.count === 1 ? t('1 smaller company') : t('{n} smaller companies', { n: c.count ?? 0 });
  }
  return c.name ? `${c.name} (${c.ticker})` : c.ticker;
}

/** "20.0% held directly, the rest through SPY.US". */
export function companyVia(c: CompanyRisk): string {
  if (c.kind === 'rest_of_fund') return t('What its companies with prices here do not explain');
  if (c.kind !== 'company') return '';
  const funds = (c.funds ?? []).join(', ');
  if (!funds) return t('Held directly');
  return c.direct_share
    ? t('{share} directly, the rest through {funds}', {
        share: formatPercent(c.direct_share, { digits: 1 }),
        funds,
      })
    : t('Through {funds}', { funds });
}

/**
 * The same risk with each fund split into the companies it owns
 * (REQ-BOOKS-TOG-7), so a company held directly and through two funds is one
 * line. What the listed companies do not explain stays as the rest of the
 * fund, and the lines still sum to the whole.
 */
@Component({
  selector: 'app-company-risk',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DataTable, TranslatePipe],
  template: `
    <app-data-table
      [caption]="'Risk by company, with your funds split into what they own' | t"
      [rows]="rows()"
      [columns]="columns"
      [rowKey]="key"
      [pageSize]="0"
      urlKey="companies"
      density="compact"
    />
    @if (view().companies.length > first) {
      <p class="more">
        <button type="button" class="btn" (click)="all.set(!all())">
          {{ all() ? ('Show fewer' | t) : ('Show all {n}' | t: { n: view().companies.length }) }}
        </button>
      </p>
    }
    @for (f of view().funds; track f.fund) {
      <p class="hint">
        {{
          '{fund}: its list is of {day}, and {share} of it is in companies with prices here.'
            | t: { fund: f.fund, day: day(f.as_of), share: share(f.measured) }
        }}
        @if (f.stale) {
          <strong>{{ 'The list is more than 120 days old.' | t }}</strong>
        }
      </p>
    }
    @if (view().funds_without_list.length) {
      <p class="hint">
        {{
          'Not split, no list of what they own: {funds}.'
            | t: { funds: view().funds_without_list.join(', ') }
        }}
      </p>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .more {
      margin: var(--space-3) 0 0;
    }
    .hint {
      max-width: var(--measure);
      margin: var(--space-3) 0 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
    strong {
      color: var(--warn);
      font-weight: var(--weight-semibold);
    }
  `,
})
export class CompanyRiskTable {
  readonly view = input.required<TogetherView>();
  protected readonly first = FIRST;
  protected readonly all = signal(false);
  protected readonly rows = computed(() =>
    this.all() ? this.view().companies : this.view().companies.slice(0, FIRST),
  );
  protected readonly key = (c: CompanyRisk) => `${c.kind}:${c.ticker}`;
  protected readonly columns: TableColumn<CompanyRisk>[] = [
    {
      key: 'company',
      label: msg('Company'),
      mobile: 'title',
      priority: 1,
      hoist: 'never',
      value: companyLabel,
    },
    {
      key: 'money_share',
      label: msg('Share of the money'),
      format: 'percent',
      digits: 1,
      priority: 1,
    },
    {
      key: 'risk_share',
      label: msg('Share of the risk'),
      format: 'percent',
      digits: 1,
      priority: 1,
      mobile: 'figure',
    },
    { key: 'funds', label: msg('How it is held'), hoist: 'never', wrap: true, value: companyVia },
  ];

  protected day(value: string): string {
    return formatDate(value);
  }
  protected share(value: number): string {
    return formatPercent(value, { digits: 0 });
  }
}
