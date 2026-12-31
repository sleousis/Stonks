import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  resource,
  signal,
  untracked,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { DemoService } from '../../api/demo.service';
import type { DemoPortfolioView, DemoPositionView } from '../../api/models';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate, formatMoney, formatPercent, toneClass } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { ChartSeries } from '../../shared/chart/chart-engine';
import { TimeSeriesChart } from '../../shared/chart/time-series-chart';
import { BusyButton } from '../../shared/ui/busy-button';
import { DataTable, type TableColumn } from '../../shared/ui/data-table/data-table';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';

/**
 * The demo portfolio (roadmap 23.17): a sample book with made-up
 * instruments and prices, so a new person can see what Stonks shows before
 * any real data. It never mixes with real books or the lake, and it is
 * labelled "Sample data" everywhere it shows.
 */
@Component({
  selector: 'app-demo-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    GuardedSection,
    RouterLink,
    PageHeader,
    ModeStamp,
    DataTable,
    TimeSeriesChart,
    EmptyState,
    ErrorState,
    LoadingState,
    TranslatePipe,
  ],
  template: `
    <app-page-header
      [title]="'Demo portfolio' | t"
      [description]="
        'A sample paper book to look around in. The instruments and prices are made up.' | t
      "
    />

    @if (demo.error(); as err) {
      <app-error-state
        [title]="'Could not load the demo' | t"
        [error]="err"
        (retry)="demo.reload()"
      />
    } @else if (!demo.hasValue()) {
      <app-loading-state [label]="'Loading the demo' | t" [rows]="4" />
    } @else if (!view()?.exists) {
      <div class="start">
        <app-empty-state
          [title]="'See Stonks with sample data' | t"
          [message]="
            'Open a demo portfolio: five made-up holdings and a year of made-up prices. It never touches your real books, and you can remove it at any time.'
              | t
          "
        >
          <button type="button" class="btn btn-primary" [appBusy]="busy()" (click)="openDemo()">
            {{ busy() ? ('Opening…' | t) : ('Open the demo' | t) }}
          </button>
        </app-empty-state>
      </div>
    } @else {
      @let d = view()!;
      <p class="band demo-band" role="note">
        <app-mode-stamp [live]="false" />
        <span class="label">{{ d.label | t }}</span>
        <span class="why">{{
          'Nothing here is real. The figures are generated and no order can use them.' | t
        }}</span>
      </p>

      <section *appSection class="overview" aria-labelledby="demo-value">
        <div class="main">
          <h2 id="demo-value" class="ov-title">{{ 'Value' | t }}</h2>
          <p class="headline-figure">{{ money(d.total_value) }}</p>
          <p class="change">
            <span class="pill num" [attr.data-tone]="tone(d.day_change)">{{
              money(d.day_change, true)
            }}</span>
            @if (dayPct(); as p) {
              <span class="num" [class]="tone(d.day_change)">{{ p }}</span>
            }
            <span class="when">{{ 'on the last sample day' | t }}</span>
          </p>
          <div class="curve">
            <app-time-series-chart
              [ariaLabel]="'Demo portfolio value over the year (sample data)' | t"
              [summary]="summary()"
              [series]="series()"
              [height]="240"
            />
            <p class="hint">
              {{ 'Marked' | t }} <span class="num">{{ day(d.as_of) }}</span>
            </p>
          </div>
        </div>
        <aside class="facts" [attr.aria-label]="'Demo facts' | t">
          <dl class="fact-list">
            <div>
              <dt>{{ 'Return' | t }}</dt>
              <dd [class]="tone(d.total_return)">{{ pct(d.total_return) }}</dd>
            </div>
            <div>
              <dt>{{ 'Started with' | t }}</dt>
              <dd>{{ money(d.start_value) }}</dd>
            </div>
            <div>
              <dt>{{ 'Cash' | t }}</dt>
              <dd>{{ money(d.cash) }}</dd>
            </div>
            <div>
              <dt>{{ 'Holdings' | t }}</dt>
              <dd>{{ d.positions?.length ?? 0 }}</dd>
            </div>
          </dl>
        </aside>
      </section>

      <section *appSection class="page-section section-flush" aria-labelledby="demo-holdings">
        <header class="section-head">
          <h2 id="demo-holdings">
            {{ 'Holdings' | t }} <span class="count num">{{ d.positions?.length ?? 0 }}</span>
          </h2>
        </header>
        <app-data-table
          [caption]="'Demo holdings (sample data)' | t"
          [rows]="d.positions ?? []"
          [columns]="columns"
          [rowKey]="rowKey"
        />
      </section>

      <section *appSection class="band next" [attr.aria-label]="'Your own portfolio' | t">
        <p>{{ "Ready for your own? Open a portfolio, or bring a broker's history in." | t }}</p>
        <div class="actions">
          <a class="btn btn-primary" routerLink="/welcome">{{ 'Set up your own' | t }}</a>
          <a class="btn" routerLink="/connections/import">{{ 'Import a CSV statement' | t }}</a>
          <button type="button" class="btn btn-ghost" [appBusy]="busy()" (click)="remove()">
            {{ 'Remove the demo' | t }}
          </button>
        </div>
      </section>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: grid;
      gap: var(--section-gap);
      grid-template-columns: minmax(0, 1fr);
      min-width: 0;
    }
    app-page-header {
      margin-bottom: -28px;
    }
    /* The demo band: the PAPER stamp, the sample label and why. */
    .demo-band {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      margin: 0;
    }
    .label {
      font-weight: var(--weight-semibold);
    }
    .why {
      color: var(--ink-2);
      font-size: var(--text-md);
    }
    /* The value and its curve, with a facts column from desktop. */
    .overview {
      display: grid;
      gap: var(--space-6) var(--column-gap);
      grid-template-columns: minmax(0, 1fr);

      @include bp.from-desktop {
        grid-template-columns: minmax(0, 1fr) 320px;
      }
    }
    .main {
      min-width: 0;
    }
    .ov-title {
      font-size: var(--text-lead);
      font-weight: var(--weight-semibold);
    }
    .headline-figure {
      margin-top: var(--space-1);

      @include bp.phone {
        font-size: var(--text-figure-fluid);
      }
    }
    .change {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      margin-top: var(--space-3);
      font-size: var(--text-md);
    }
    .pill {
      padding: 2px var(--space-2);
      border-radius: var(--r-pill);
      background: var(--sunk);
      font-weight: var(--weight-semibold);
    }
    .pill[data-tone='gain'] {
      background: var(--up-soft);
      color: var(--up);
    }
    .pill[data-tone='loss'] {
      background: var(--down-soft);
      color: var(--down);
    }
    .when {
      color: var(--ink-2);
    }
    .curve {
      margin-top: var(--space-5);
    }
    .hint {
      margin-top: var(--space-2);
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .facts {
      min-width: 0;

      @include bp.from-desktop {
        padding-top: var(--space-6);
      }
    }
    .next {
      display: grid;
      gap: var(--space-3);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    @include bp.phone {
      .actions {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(100%, 9rem), 1fr));
      }
      .actions .btn-primary {
        grid-column: 1 / -1;
      }
    }
  `,
})
export class DemoPage {
  private readonly api = inject(DemoService);
  private readonly confirm = inject(ConfirmService);

  /** The sample book's own currency. */
  private readonly currency = () => this.view()?.currency;
  protected readonly columns: TableColumn<DemoPositionView>[] = [
    { key: 'ticker', label: msg('Ticker'), mobile: 'title' },
    { key: 'name', label: msg('Name'), mobile: 'inline' },
    { key: 'quantity', label: msg('Shares'), format: 'quantity' },
    { key: 'price', label: msg('Price'), format: 'price', currency: this.currency },
    {
      key: 'value',
      label: msg('Value'),
      format: 'money',
      currency: this.currency,
      mobile: 'figure',
    },
    { key: 'weight', label: msg('Weight'), format: 'percent' },
    { key: 'pnl', label: msg('P&L'), format: 'signedMoney', currency: this.currency, tone: true },
    { key: 'pnl_pct', label: msg('Return'), format: 'signedPercent', tone: true, mobile: 'figure' },
  ];
  protected readonly rowKey = (p: DemoPositionView) => p.ticker;
  protected readonly busy = signal(false);
  protected readonly demo = resource({ loader: () => this.api.get() });
  /** A fresh open or remove replaces the loaded view without a reload. */
  private readonly override = signal<DemoPortfolioView | null>(null);
  protected readonly view = computed<DemoPortfolioView | null>(
    () => this.override() ?? (this.demo.hasValue() ? this.demo.value() : null),
  );

  protected readonly series = computed<ChartSeries[]>(() => [
    {
      id: 'value',
      label: t('Value (sample)'),
      kind: 'line',
      color: 'primary',
      format: 'money',
      currency: this.currency(),
      points: (this.view()?.curve ?? []).map((p) => ({ time: p.day, value: p.value })),
    },
  ]);

  protected readonly summary = computed(() => {
    const d = this.view();
    if (!d?.exists) return null;
    return t('Sample data: from {start} to {end}, {change}.', {
      start: formatMoney(d.start_value, { currency: d.currency }),
      end: formatMoney(d.total_value, { currency: d.currency }),
      change: formatPercent(d.total_return, { signed: true }),
    });
  });

  protected readonly dayPct = computed(() => {
    const d = this.view();
    if (!d?.exists || !d.total_value || d.day_change == null) return null;
    return formatPercent(d.day_change / (d.total_value - d.day_change), { signed: true });
  });

  protected money(value: number | null | undefined, signed = false): string {
    return formatMoney(value, { currency: this.currency(), signed });
  }

  protected pct(value: number | null | undefined): string {
    return formatPercent(value, { signed: true });
  }

  protected tone(value: number | null | undefined): 'gain' | 'loss' | '' {
    return toneClass(value);
  }

  protected day(value: string | null | undefined): string {
    return formatDate(value);
  }

  /**
   * `?open=1`: "See a demo" opens the demo straight away, rather than a page
   * with one more button (F45). Once per visit, so removing it stays removed,
   * also after a reload that finds the demo already open.
   */
  readonly open = input<string | undefined>();
  private autoOpened = false;
  private readonly autoOpen = effect(() => {
    if (this.open() !== '1' || this.autoOpened || !this.demo.hasValue()) return;
    this.autoOpened = true;
    if (untracked(() => this.view()?.exists)) return;
    untracked(() => void this.openDemo());
  });

  protected async openDemo(): Promise<void> {
    this.busy.set(true);
    try {
      this.override.set(await this.api.open());
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  protected async remove(): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Remove the demo portfolio?'),
      message: t('Only the sample goes. Nothing real changes. You can open a new one later.'),
      confirmLabel: t('Remove demo'),
    });
    if (!ok) return;
    this.busy.set(true);
    try {
      await this.api.remove();
      this.override.set({ exists: false, label: t('Sample data') } as DemoPortfolioView);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
