import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { TogetherView } from '../../../api/models';
import { formatMoney, formatPercent } from '../../../core/format/format';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { HelpTip } from '../../../shared/ui/help-tip';
import { alikeText, cashShare, ledgerEntries, noFigureText, scaleOf } from './together-model';

interface Bar {
  text: string;
  /** Length of the bar, 0 to 100. */
  width: number;
  /** A short position, or a holding that takes risk away: drawn as an outline. */
  minus: boolean;
}

interface Line {
  key: string;
  ticker: string | null;
  label: string | null;
  name: string | null;
  value: string | null;
  money: Bar;
  risk: Bar;
  closest: { ticker: string; alike: string } | null;
  note: string | null;
}

/**
 * Money against risk (REQ-BOOKS-TOG-4): the share of the money grows left
 * and the share of the risk grows right from one spine, on one scale, so a
 * holding that carries more than its money shows at once. Names that act
 * like one stand under a shared line with their sum. On phones the two bars
 * stack, still on one scale. Names without a figure close the list, each
 * with its reason.
 */
@Component({
  selector: 'app-risk-ledger',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgTemplateOutlet, RouterLink, TranslatePipe, HelpTip],
  template: `
    <ng-template #bars let-b>
      <td class="money" [attr.data-label]="'Money' | t">
        <span class="num">{{ b.money.text }}</span>
        <span class="track" aria-hidden="true"
          ><span
            class="bar"
            [class.minus]="b.money.minus"
            [style.inline-size.%]="b.money.width"
          ></span
        ></span>
      </td>
      <td class="risk" [attr.data-label]="'Risk' | t">
        <span class="track" aria-hidden="true"
          ><span
            class="bar"
            [class.minus]="b.risk.minus"
            [style.inline-size.%]="b.risk.width"
          ></span
        ></span>
        <span class="num">{{ b.risk.text }}</span>
      </td>
    </ng-template>
    @if (view().holdings.length) {
      <table class="ledger">
        <caption class="visually-hidden">
          {{
            'Each holding with its share of the money, its share of the risk and what it moves most like'
              | t
          }}
        </caption>
        <thead>
          <tr>
            <th scope="col">{{ 'Holding' | t }}</th>
            <th scope="col" class="end">{{ 'Share of the money' | t }}</th>
            <th scope="col">{{ 'Share of the risk' | t }} <app-help-tip term="risk_share" /></th>
            <th scope="col" class="like">{{ 'Moves most like' | t }}</th>
          </tr>
        </thead>
        @for (block of blocks(); track block.key) {
          <tbody [class.group]="block.sum">
            @if (block.sum; as s) {
              <tr class="sum">
                <th scope="rowgroup" class="who">
                  <span class="together">{{ s.label }}</span>
                  <span class="sub">{{ s.note }}</span>
                </th>
                <ng-container
                  [ngTemplateOutlet]="bars"
                  [ngTemplateOutletContext]="{ $implicit: s }"
                />
                <td class="like"></td>
              </tr>
            }
            @for (r of block.rows; track r.key) {
              <tr>
                <th scope="row" class="who card-money">
                  @if (r.ticker) {
                    <a
                      class="ticker ticker-link"
                      [routerLink]="['/charts', r.ticker]"
                      [attr.aria-label]="'Chart of {ticker}' | t: { ticker: r.ticker }"
                      >{{ r.ticker }}</a
                    >
                  } @else {
                    <span>{{ r.label }}</span>
                  }
                  <span class="sub">
                    @if (r.name) {
                      <span class="name">{{ r.name }}</span>
                    }
                    @if (r.value) {
                      <span class="num value">{{ r.value }}</span>
                    }
                    @if (r.note) {
                      <span>{{ r.note }}</span>
                    }
                  </span>
                </th>
                <ng-container
                  [ngTemplateOutlet]="bars"
                  [ngTemplateOutletContext]="{ $implicit: r }"
                />
                <td class="like" [attr.data-label]="'Moves most like' | t">
                  @if (r.closest; as c) {
                    <span class="near"
                      ><span class="ticker">{{ c.ticker }}</span>
                      <span class="num">{{ c.alike }}</span></span
                    >
                  }
                </td>
              </tr>
            }
          </tbody>
        }
      </table>
    }

    @if (leftOut().length) {
      <div class="out">
        <h3>{{ 'No figure for these' | t }}</h3>
        <ul>
          @for (o of leftOut(); track o.ticker + o.reason) {
            <li>
              <span class="ticker">{{ o.ticker }}</span>
              @if (o.money) {
                <span class="num-text share">{{ o.money }}</span>
              }
              <span class="why">{{ o.why }}</span>
            </li>
          }
        </ul>
      </div>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
      min-width: 0;
      --bar: 12px;
    }
    .ledger {
      width: 100%;
      border-collapse: collapse;
      font-size: var(--text-md);
    }
    thead th {
      height: 36px;
      padding: 0 var(--space-3);
      border-bottom: 1px solid var(--rule);
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
      text-align: left;
      white-space: nowrap;
    }
    thead th:first-child {
      padding-left: 0;
    }
    thead .end {
      text-align: right;
    }
    /* The spine: money on its left, risk on its right, in columns of one
       width so that both sides share a scale. */
    .money,
    thead .end {
      width: 25%;
      border-right: 1px solid var(--rule-strong);
    }
    .risk {
      width: 25%;
    }
    tbody th,
    tbody td {
      height: var(--row-h);
      padding: var(--space-2) var(--space-3);
      text-align: left;
      vertical-align: middle;
    }
    tbody {
      border-bottom: 1px solid var(--rule);
    }
    tbody .who {
      max-width: 0;
      padding-left: 0;
      font-weight: var(--weight-regular);
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .together {
      font-weight: var(--weight-semibold);
    }
    .sub {
      display: flex;
      flex-wrap: wrap;
      gap: 0 var(--space-2);
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .name {
      max-width: 100%;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    tbody .money,
    tbody .risk {
      padding-block: 0;
      white-space: nowrap;
    }
    tbody .money {
      padding-right: 0;
    }
    tbody .risk {
      padding-left: 0;
    }
    .money .num,
    .risk .num {
      display: inline-block;
      width: 4.5rem;
      vertical-align: middle;
    }
    .money .num {
      text-align: left;
    }
    .risk .num {
      text-align: right;
    }
    .track {
      display: inline-flex;
      width: calc(100% - 4.5rem);
      vertical-align: middle;
    }
    .money .track {
      justify-content: flex-end;
    }
    .bar {
      min-width: 1px;
      height: var(--bar);
      background: var(--ink);
    }
    .money .bar {
      background: var(--rule-control);
    }
    .bar.minus {
      border: 1px solid var(--ink-2);
      background: none;
    }
    .sum .num {
      font-weight: var(--weight-semibold);
    }
    /* The members of a group: one step in, on slimmer bars. */
    .group tr:not(.sum) {
      --bar: 5px;
    }
    .group tr:not(.sum) .who {
      padding-left: var(--space-5);
    }
    .group tr:not(.sum) > * {
      height: 44px;
    }
    .like {
      width: 19%;
    }
    .near {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 0 var(--space-2);
    }
    .near .num {
      color: var(--muted);
    }
    .out {
      padding: var(--space-5) 0 0;
    }
    .out h3 {
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
    }
    .out ul {
      margin: var(--space-2) 0 0;
      padding: 0;
      list-style: none;
    }
    .out li {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 0 var(--space-3);
      padding: var(--space-2) 0;
      border-top: 1px solid var(--rule);
      font-size: var(--text-sm);
    }
    .why {
      color: var(--ink-2);
      flex: 1 1 18rem;
      max-width: var(--measure);
    }
    .share {
      color: var(--muted);
    }

    @include bp.phone {
      .ledger,
      tbody {
        display: block;
      }
      thead {
        position: absolute;
        width: 1px;
        height: 1px;
        overflow: hidden;
        clip: rect(0 0 0 0);
      }
      tbody {
        padding: var(--space-3) 0;
      }
      tbody tr {
        display: grid;
        gap: var(--space-1);
      }
      tbody tr + tr {
        margin-top: var(--space-3);
      }
      tbody th,
      tbody td,
      .group tr:not(.sum) > * {
        width: auto;
        max-width: none;
        height: auto;
        padding: 0;
        border: 0;
      }
      .group tr:not(.sum) {
        padding-left: var(--space-4);
      }
      .group tr:not(.sum) .who {
        padding-left: 0;
      }
      /* The money stands on the first line, across from the name. */
      tbody .who {
        position: relative;
        max-width: none;
      }
      .value {
        position: absolute;
        top: 0;
        right: 0;
        color: var(--ink);
        font-size: var(--text-md);
      }
      .ticker-link {
        display: inline-flex;
        align-items: center;
        min-height: var(--touch-min);
        margin-block: -10px;
      }
      /* Label, figure, bar: both bars start at one edge, so they compare. */
      td.money,
      td.risk {
        display: grid;
        grid-template-columns: 3.75rem 4rem minmax(0, 1fr);
        align-items: center;
      }
      td.money::before,
      td.risk::before {
        content: attr(data-label);
        color: var(--muted);
        font-size: var(--text-xs);
      }
      td.money .num,
      td.risk .num {
        order: 1;
        width: auto;
        padding-right: var(--space-2);
        text-align: right;
      }
      .ledger .track {
        order: 2;
        width: 100%;
      }
      td.money .track {
        justify-content: flex-start;
      }
      td.like:empty {
        display: none;
      }
      td.like {
        color: var(--muted);
        font-size: var(--text-sm);
      }
      td.like:has(.near)::before {
        content: attr(data-label);
        margin-right: var(--space-2);
        font-size: var(--text-xs);
      }
    }
  `,
})
export class RiskLedger {
  readonly view = input.required<TogetherView>();
  private readonly scale = computed(() => scaleOf(this.view()));

  protected readonly blocks = computed(() => {
    const view = this.view();
    const rows = ledgerEntries(view).map((e) => ({
      key: e.tickers.join('|'),
      sum: e.group
        ? {
            label: t('{names} act like one', { names: listed(e.tickers) }),
            note: t('{alike} alike on average', { alike: alikeText(e.group.alike) }),
            money: this.bar(e.group.money_share),
            risk: this.bar(e.group.risk_share),
          }
        : null,
      rows: e.rows.map((h): Line => ({
        key: h.ticker,
        ticker: h.ticker,
        label: null,
        name: h.name ?? null,
        value: h.value == null ? null : formatMoney(h.value, { currency: view.currency }),
        money: this.bar(h.money_share),
        risk: this.bar(h.risk_share),
        closest: h.closest ? { ticker: h.closest, alike: alikeText(h.closest_alike) } : null,
        note: (h.risk_share ?? 0) < 0 ? t('Takes risk away') : null,
      })),
    }));
    const cash = cashShare(view);
    if (cash) {
      rows.push({
        key: 'cash',
        sum: null,
        rows: [
          {
            key: 'cash',
            ticker: null,
            label: t('Cash'),
            name: null,
            value: formatMoney(view.cash, { currency: view.currency }),
            money: this.bar(cash),
            risk: this.bar(0),
            closest: null,
            note: null,
          },
        ],
      });
    }
    return rows;
  });

  protected readonly leftOut = computed(() =>
    this.view().left_out.map((o) => ({
      ticker: o.ticker,
      reason: o.reason,
      money: o.money_share
        ? t('{share} of the money', { share: formatPercent(o.money_share, { digits: 1 }) })
        : null,
      why: noFigureText(o),
    })),
  );

  private bar(share: number | null | undefined): Bar {
    return {
      text: formatPercent(share, { digits: 1 }),
      width: share == null ? 0 : (Math.abs(share) / this.scale()) * 100,
      minus: (share ?? 0) < 0,
    };
  }
}

/** "A, B and C", at most four names and then a count. */
export function listed(names: readonly string[]): string {
  const shown = names.length > 4 ? names.slice(0, 3) : names;
  const rest = names.length - shown.length;
  if (rest > 0) {
    return t('{names} and {n} more', { names: shown.join(', '), n: rest });
  }
  const last = shown.at(-1) ?? '';
  return shown.length < 2 ? last : `${shown.slice(0, -1).join(', ')} ${t('and')} ${last}`;
}
