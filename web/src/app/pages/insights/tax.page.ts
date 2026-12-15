import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { TaxSettingsView } from '../../api/models';
import { TaxService } from '../../api/tax.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDateTime, formatMoney, isoDay } from '../../core/format/format';
import { ApiError, errorMessage } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { saveFile } from '../../shared/ui/export-button';
import { LeftOutNote, STALE_RATE, StaleNote, WriteError } from '../../shared/ui/figure-notes';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { HelpTip } from '../../shared/ui/help-tip';
import { NoBook, bookState } from '../../shared/ui/no-book';
import { PageHeader } from '../../shared/ui/page-header';
import { PermissionNote } from '../../shared/ui/permission-note';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { currencyChoices } from './currencies';
import { InsightsNav } from './insights-nav';
import { isReadOnly } from '../../shared/ui/portfolio-picker';
import { LotPicks } from './lot-picks';
import { TaxSettingsReadOnly } from './tax-settings-view';
import { TaxYearCard } from './tax-year-card';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BookStamp } from '../../shared/ui/book-stamp';

type Jurisdiction = TaxSettingsView['jurisdiction'];
type LotMethod = TaxSettingsView['lot_method'];
type Domicile = NonNullable<TaxSettingsView['domicile']>;
type TaxFile = 'gains' | 'dividends' | 'lots' | 'pack';

export const JURISDICTIONS: readonly SegmentOption<Jurisdiction>[] = [
  { value: 'us', label: msg('United States') },
  { value: 'eu', label: msg('European Union') },
  { value: 'uk', label: msg('United Kingdom') },
  { value: 'cy', label: msg('Cyprus') },
];

export const DOMICILES: readonly SegmentOption<Domicile>[] = [
  { value: 'non_domiciled', label: msg('Non-domiciled') },
  { value: 'domiciled', label: msg('Domiciled') },
];

export const LOT_METHODS: readonly SegmentOption<LotMethod>[] = [
  { value: 'fifo', label: msg('Oldest first (FIFO)') },
  { value: 'specific', label: msg('Specific lots') },
];

/** `YYYY-MM-DD` of a date in the person's time zone. */
export function localDay(d: Date): string {
  return isoDay(d);
}

/** The last few tax years, this one first. */
export function taxYears(now = new Date(), count = 6): number[] {
  const year = Number(isoDay(now).slice(0, 4));
  return Array.from({ length: count }, (_, i) => year - i);
}

const CURRENCY = /^[A-Z]{3}$/;

/**
 * Tax settings of the picked portfolio: base currency, where you file, how
 * sales pick their lots (oldest first or your picks), US wash sales, the
 * picks themselves, the yearly CSVs (realized gains, dividends) and the open
 * lots on a day.
 */
@Component({
  selector: 'app-tax-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    BookStamp,
    TranslatePipe,
    RouterLink,
    HelpTip,
    PageHeader,
    InsightsNav,
    NoBook,
    Segmented,
    PermissionNote,
    LotPicks,
    TaxSettingsReadOnly,
    TaxYearCard,
    LoadingState,
    ErrorState,
    LeftOutNote,
    StaleNote,
    WriteError,
  ],
  template: `
    <app-page-header
      [title]="'Tax' | t"
      [description]="
        'How sales pick their lots, and the yearly files for you or your accountant. Estimates only, not a tax filing and not tax advice.'
          | t
      "
    >
      <app-book-stamp stamp />
    </app-page-header>
    <app-insights-nav />

    @if (book() === 'none') {
      <app-no-book
        importCsv
        [message]="'Tax settings and yearly files show here once you have a portfolio.' | t"
      />
    } @else {
      <app-tax-year-card
        class="year-card"
        [portfolio]="portfolioId()"
        [paper]="paper()"
        [version]="version()"
      />
      <div class="cols">
        <section *appSection class="page-section" aria-labelledby="tax-settings-title">
          <div class="section-head">
            <h2 id="tax-settings-title">{{ 'Settings' | t }}</h2>
          </div>
          <div class="section-body">
            @if (settings.error(); as err) {
              <app-error-state
                [title]="'Could not load the tax settings' | t"
                [error]="err"
                (retry)="settings.reload()"
              />
            } @else if (!settings.hasValue()) {
              <app-loading-state [label]="'Loading the tax settings' | t" [rows]="4" />
            } @else if (!canManage()) {
              <app-tax-settings-view [settings]="settings.value()" />
            } @else {
              <form class="form-grid" (submit)="$event.preventDefault(); save()" novalidate>
                @if (locked()) {
                  <div class="callout locked" data-tone="warn" role="note" id="tax-locked">
                    <p class="callout-title">
                      {{
                        'Base currency and where you file are locked while this portfolio trades real money.'
                          | t
                      }}
                    </p>
                    <p>
                      {{ lockedLead | t }}
                      <a routerLink="/going-live" [queryParams]="{ portfolio: portfolioId() }">{{
                        'Going live' | t
                      }}</a>
                      {{ 'page. The lot method and wash sales can still change.' | t }}
                    </p>
                  </div>
                }
                <div class="field">
                  <span class="label-row">
                    <label for="tax-base">{{ 'Base currency' | t }}</label>
                    <app-help-tip term="base_currency" />
                  </span>
                  <select
                    id="tax-base"
                    class="input base"
                    [disabled]="!canManage() || locked()"
                    [attr.aria-invalid]="baseError() ? true : null"
                    [attr.aria-describedby]="baseError() ? 'tax-base-error' : 'tax-base-hint'"
                    (change)="base.set($any($event.target).value)"
                  >
                    @for (c of currencies(); track c.code) {
                      <option [value]="c.code" [selected]="c.code === base()">
                        {{ c.code }} {{ c.name | t }}
                      </option>
                    }
                  </select>
                  @if (baseError(); as e) {
                    <span id="tax-base-error" class="error">{{ e }}</span>
                  } @else {
                    <span id="tax-base-hint" class="hint">{{
                      'Values, profit and loss and the tax files are shown in it.' | t
                    }}</span>
                  }
                </div>
                <div class="field">
                  <span class="label" aria-hidden="true">{{ 'Where you file' | t }}</span>
                  @if (locked()) {
                    <p class="fixed" aria-describedby="tax-locked">
                      <span class="visually-hidden">{{ 'Where you file:' | t }} </span>{{
                        whereLabel()
                      }}
                    </p>
                  } @else {
                    <app-segmented
                      [label]="'Where you file' | t"
                      [options]="jurisdictions"
                      [(value)]="where"
                    />
                  }
                  @if (settings.value().coverage && settings.value().jurisdiction === where()) {
                    <span class="hint coverage">{{ settings.value().coverage }}</span>
                  }
                  <span class="hint">
                    {{
                      'Stonks supports only these four. For anywhere else the estimates do not follow the local rules.'
                        | t
                    }}
                  </span>
                </div>
                @if (where() === 'cy') {
                  <div class="field">
                    <span class="label" aria-hidden="true">{{ 'Cyprus domicile' | t }}</span>
                    <app-segmented
                      [label]="'Cyprus domicile' | t"
                      [options]="domiciles"
                      [(value)]="domicile"
                    />
                    <span class="hint">
                      {{
                        'Domiciled owners pay the Special Defence Contribution on dividends. Non-domiciled owners pay none.'
                          | t
                      }}
                    </span>
                  </div>
                  @if (settings.value().jurisdiction === 'cy') {
                    <div class="callout" role="note">
                      @if (settings.value().exemption; as rule) {
                        <p>{{ rule }}</p>
                      }
                      @if (settings.value().adviser_note; as note) {
                        <p>{{ note }}</p>
                      }
                    </div>
                  }
                }
                @if (where() === 'uk') {
                  <!-- HMRC decides the order, so there is no lot method to pick (REQ-BOOKS-TAX-21). -->
                  <div class="callout uk-matching" role="note">
                    <p>
                      {{
                        'UK share matching: a sale takes the cost of shares bought the same day, then in the 30 days after it, then the average cost of your section 104 holding.'
                          | t
                      }}
                    </p>
                  </div>
                } @else {
                  <div class="field">
                    <span class="label-row">
                      <span class="label" aria-hidden="true">{{ 'Lots a sale closes' | t }}</span>
                      <app-help-tip term="lot" />
                    </span>
                    <app-segmented
                      [label]="'Lots a sale closes' | t"
                      [options]="methods"
                      [(value)]="method"
                    />
                  </div>
                  <p class="hint">
                    @if (method() === 'fifo') {
                      {{ 'A sale closes the oldest shares first.' | t }}
                    } @else {
                      {{
                        'Pick the buys each sale closes below. Shares you do not pick close oldest first.'
                          | t
                      }}
                    }
                  </p>
                }
                @if (where() === 'us') {
                  <span class="label-row">
                    <label class="check">
                      <input
                        type="checkbox"
                        [disabled]="!canManage()"
                        [checked]="washSales()"
                        (change)="washSales.set($any($event.target).checked)"
                        aria-describedby="tax-wash-hint"
                      />
                      {{ 'Wash sale adjustment' | t }}
                    </label>
                    <app-help-tip term="wash_sale" />
                  </span>
                  <p id="tax-wash-hint" class="hint">
                    {{
                      'A loss is put off when you buy the same ticker within 30 days before or after the sale.'
                        | t
                    }}
                  </p>
                }
                <div class="actions">
                  <button
                    type="submit"
                    class="btn btn-primary"
                    [disabled]="!canManage() || busy() || !dirty()"
                    [attr.aria-busy]="busy()"
                  >
                    {{ 'Save settings' | t }}
                  </button>
                  @if (canManage() && !dirty()) {
                    <span class="muted">{{ 'No changes to save.' | t }}</span>
                  }
                  <app-permission-note permission="portfolio.manage" />
                  @if (settings.value().updated_at; as at) {
                    <span class="muted saved">{{
                      'Last changed {when}' | t: { when: when(at) }
                    }}</span>
                  }
                </div>
                <app-write-error [message]="failed()" />
              </form>
            }
          </div>
        </section>

        <section *appSection class="page-section" aria-labelledby="tax-files-title">
          <div class="section-head">
            <h2 id="tax-files-title">{{ 'Tax files' | t }}</h2>
          </div>
          <div class="section-body files">
            <div class="field">
              <label for="tax-year">{{ 'Tax year' | t }}</label>
              <select
                id="tax-year"
                class="input num"
                [value]="year()"
                (change)="year.set(+$any($event.target).value)"
              >
                @for (y of years; track y) {
                  <option [value]="y">{{ y }}</option>
                }
              </select>
            </div>
            <div class="downloads">
              <button
                type="button"
                class="btn"
                [disabled]="downloading() !== null"
                [attr.aria-busy]="downloading() === 'pack'"
                (click)="downloadPack()"
              >
                {{ downloading() === 'pack' ? ('Preparing file' | t) : ('Tax pack (ZIP)' | t) }}
              </button>
              <button
                type="button"
                class="btn"
                [disabled]="downloading() !== null"
                [attr.aria-busy]="downloading() === 'gains'"
                (click)="download('gains')"
              >
                {{
                  downloading() === 'gains' ? ('Preparing file' | t) : ('Realized gains CSV' | t)
                }}
              </button>
              <button
                type="button"
                class="btn"
                [disabled]="downloading() !== null"
                [attr.aria-busy]="downloading() === 'dividends'"
                (click)="download('dividends')"
              >
                {{ downloading() === 'dividends' ? ('Preparing file' | t) : ('Dividends CSV' | t) }}
              </button>
            </div>
            @if (dividends.error(); as err) {
              <app-error-state
                [title]="'Could not load the dividends of this year' | t"
                [error]="err"
                (retry)="dividends.reload()"
              />
            } @else if (dividends.isLoading() && !dividends.hasValue()) {
              <app-loading-state [label]="'Loading the dividends' | t" [rows]="1" />
            } @else if (dividends.hasValue() && dividends.value().jurisdiction === 'cy') {
              @let d = dividends.value();
              <dl class="dividends" [attr.aria-label]="'Dividends in {year}' | t: { year: d.year }">
                <div>
                  <dt>{{ 'Dividends {year}' | t: { year: d.year } }}</dt>
                  <dd class="num">{{ money(d.gross, d.base_currency) }}</dd>
                </div>
                <div>
                  <dt>{{ 'Withheld' | t }}</dt>
                  <dd class="num">{{ money(d.withholding, d.base_currency) }}</dd>
                </div>
                <div>
                  <dt>
                    {{ 'Defence contribution ({rate})' | t: { rate: pct(d.contribution_rate) } }}
                  </dt>
                  <dd class="num">{{ money(d.contribution, d.base_currency) }}</dd>
                </div>
              </dl>
              @if (d.domicile === 'non_domiciled') {
                <p class="hint">
                  {{ 'Non-domiciled: no Special Defence Contribution on dividends.' | t }}
                </p>
              }
              @if (d.unconverted > 0) {
                <app-left-out-note [text]="leftOut(d.unconverted)" />
              }
              @if (d.fx_stale_day; as old) {
                <app-stale-note [day]="old" [text]="staleRate | t" />
              }
            }
            <p class="hint">
              {{
                'The tax pack holds the gains, dividends, fees and interest of the year and the lots still open at its end.'
                  | t
              }}
            </p>
            <p class="hint">
              {{
                'Gains list each lot sold in the year with its cost, proceeds and holding period. Dividends list gross, withholding and net. Amounts also come in the base currency.'
                  | t
              }}
            </p>
            <div class="field">
              <label for="tax-lots-day">{{ 'Open lots on' | t }}</label>
              <input
                id="tax-lots-day"
                class="input num"
                type="date"
                [max]="today"
                [value]="lotsDay()"
                (change)="lotsDay.set($any($event.target).value || today)"
              />
            </div>
            <div class="downloads">
              <button
                type="button"
                class="btn"
                [disabled]="downloading() !== null"
                [attr.aria-busy]="downloading() === 'lots'"
                (click)="downloadLots()"
              >
                {{ downloading() === 'lots' ? ('Preparing file' | t) : ('Open lots CSV' | t) }}
              </button>
            </div>
            <p class="hint">
              {{ 'Open lots list what you still hold, lot by lot: cost basis' | t }}
              <app-help-tip term="cost_basis" />{{ ', days held, short or long term' | t }}
              <app-help-tip term="long_term" />
              {{ 'and the day it turns long term, and the gain at the latest close.' | t }}
            </p>
          </div>
        </section>
      </div>

      @if (
        settings.hasValue() &&
        settings.value().lot_method === 'specific' &&
        settings.value().jurisdiction !== 'uk'
      ) {
        <section *appSection class="page-section lots" aria-labelledby="tax-lots-title">
          <div class="section-head">
            <h2 id="tax-lots-title">
              {{ 'Specific lots' | t }} <app-help-tip term="specific_lots" />
            </h2>
          </div>
          <div class="section-body">
            <app-lot-picks
              [portfolioId]="portfolioId()"
              [canManage]="canManage()"
              (saved)="refresh()"
            />
          </div>
        </section>
      }
    }
  `,
  styles: `
    .year-card {
      display: block;
      margin-bottom: var(--section-gap);
    }
    .lots {
      margin-top: var(--section-gap);
    }
    .base {
      max-width: 16rem;
    }
    .actions,
    .downloads {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .saved {
      font-size: var(--text-sm);
    }
    .files {
      display: grid;
      gap: var(--space-3);
    }
    .files .hint {
      max-width: 70ch;
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .field select {
      max-width: 10rem;
    }
    .label-row {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
    }
    .label {
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
    }
    .fixed {
      margin: 0;
      color: var(--ink-2);
    }
    .dividends {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr));
      gap: var(--space-2);
      margin: 0;
    }
    .dividends dt {
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .dividends dd {
      margin: 0;
    }
  `,
})
export class TaxPage {
  protected readonly lockedLead = msg(
    "They are also your broker account's profile: the account rules and the tax files rely on them, so they cannot change under real positions. To change them, move the portfolio back to Broker paper on its",
  );
  private readonly tax = inject(TaxService);
  private readonly ctx = inject(PortfolioContextService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
  private readonly confirm = inject(ConfirmService);
  private readonly doc = inject(DOCUMENT);

  protected readonly book = computed(() => bookState(this.ctx));
  protected readonly portfolioId = computed(() => this.ctx.selectedId());
  /** Simulated money (not Live, not a real account Stonks only reads). */
  protected readonly paper = computed(() => {
    const p = this.ctx.current();
    return !!p && p.trading !== 'live' && !isReadOnly(p);
  });
  protected readonly canManage = computed(() => this.session.can('portfolio.manage'));

  protected readonly settings = resource({
    params: () => (this.book() === 'ready' ? { portfolio: this.portfolioId() } : undefined),
    loader: () => this.tax.settings(),
  });
  private readonly loaded = computed(() =>
    this.settings.hasValue() ? this.settings.value() : undefined,
  );

  protected readonly base = linkedSignal(() => this.loaded()?.base_currency ?? '');
  /** A select of currencies (F80), the stored one kept when it is not listed. */
  protected readonly currencies = computed(() =>
    currencyChoices(this.loaded()?.base_currency ?? this.base()),
  );
  protected readonly where = linkedSignal<Jurisdiction>(() => this.loaded()?.jurisdiction ?? 'us');
  protected readonly method = linkedSignal<LotMethod>(() => this.loaded()?.lot_method ?? 'fifo');
  protected readonly washSales = linkedSignal(() => this.loaded()?.wash_sales ?? true);
  protected readonly domicile = linkedSignal<Domicile>(
    () => this.loaded()?.domicile ?? 'non_domiciled',
  );
  /** Real money: base currency and jurisdiction cannot change (the server refuses). */
  protected readonly locked = computed(() => this.loaded()?.locked ?? false);
  protected readonly whereLabel = computed(() =>
    t(JURISDICTIONS.find((j) => j.value === this.where())?.label ?? this.where()),
  );
  protected readonly baseError = signal<string | null>(null);
  protected readonly busy = signal(false);
  /** Why the last save failed, shown under the button (REQ-BOOKS-ST-5). */
  protected readonly failed = linkedSignal<string | null, string | null>({
    source: () => this.portfolioId(),
    computation: () => null,
  });
  /** Grows with each saved change, so the estimate and the dividends are read again. */
  protected readonly version = signal(0);
  protected readonly dirty = computed(() => {
    const s = this.loaded();
    if (!s) return false;
    return (
      this.base().trim() !== s.base_currency ||
      this.where() !== s.jurisdiction ||
      this.method() !== s.lot_method ||
      this.washSales() !== s.wash_sales ||
      this.domicile() !== (s.domicile ?? 'non_domiciled')
    );
  });

  protected readonly jurisdictions = JURISDICTIONS;
  protected readonly methods = LOT_METHODS;
  protected readonly domiciles = DOMICILES;
  protected readonly years = taxYears();
  protected readonly year = signal(this.years[0]);
  /** The year's dividends with the Cyprus defence contribution, read again after each save. */
  protected readonly dividends = resource({
    params: () =>
      this.book() === 'ready' && this.loaded()
        ? { portfolio: this.portfolioId(), year: this.year(), v: this.version() }
        : undefined,
    loader: ({ params }) => this.tax.dividendYear(params.year),
  });
  protected readonly staleRate = STALE_RATE;
  protected readonly leftOut = (n: number) =>
    n === 1
      ? t('1 dividend is left out: no exchange rate converts it.')
      : t('{n} dividends are left out: no exchange rate converts them.', { n });
  protected readonly money = (n: number, currency: string) => formatMoney(n, { currency });
  protected readonly pct = (n: number) => `${Math.round(n * 1000) / 10}%`;
  protected readonly downloading = signal<TaxFile | null>(null);
  /** Today as YYYY-MM-DD in local time: the open-lot report's default and latest day. */
  protected readonly today = localDay(new Date());
  protected readonly lotsDay = signal(this.today);
  protected readonly when = (at: string) => formatDateTime(at);

  protected async save(): Promise<void> {
    const base = this.base().trim().toUpperCase();
    if (!CURRENCY.test(base)) {
      this.baseError.set(t('Enter a three-letter currency code, like USD.'));
      return;
    }
    this.baseError.set(null);
    const before = this.loaded()?.base_currency;
    if (before && base !== before) {
      // Every value and tax file turns to the new currency: ask first (F80).
      const ok = await this.confirm.confirm({
        title: t('Show {portfolio} in {currency}?', {
          portfolio: this.ctx.current()?.name ?? t('this portfolio'),
          currency: base,
        }),
        message: t(
          'Values, profit and loss and the tax files show in {currency} instead of {before}.',
          {
            currency: base,
            before,
          },
        ),
        confirmLabel: t('Change to {currency}', { currency: base }),
      });
      if (!ok) return;
    }
    this.failed.set(null);
    this.busy.set(true);
    try {
      await this.tax.updateSettings({
        base_currency: base,
        jurisdiction: this.where(),
        lot_method: this.method(),
        wash_sales: this.washSales(),
        domicile: this.domicile(),
      });
      this.toasts.success(t('Saved the tax settings.'));
      this.settings.reload();
      this.refresh();
      // The header, the picker and every page show money in the new currency.
      if (before && base !== before) await this.ctx.load(true);
    } catch (err) {
      this.failed.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  /** Read every figure the settings or the picks feed again (REQ-BOOKS-ST-4). */
  protected refresh(): void {
    this.version.update((v) => v + 1);
  }

  protected download(kind: 'gains' | 'dividends'): Promise<void> {
    const year = this.year();
    return this.save_(kind, `stonks-tax-${kind}-${year}.csv`, () => this.tax.download(kind, year));
  }

  protected downloadPack(): Promise<void> {
    const year = this.year();
    return this.save_('pack', `stonks-tax-pack-${year}.zip`, () => this.tax.pack(year));
  }

  protected downloadLots(): Promise<void> {
    const day = this.lotsDay();
    return this.save_('lots', `stonks-tax-lots-${day}.csv`, () => this.tax.openLots(day));
  }

  private async save_(kind: TaxFile, filename: string, fetch: () => Promise<Blob>): Promise<void> {
    this.downloading.set(kind);
    try {
      saveFile(this.doc, { blob: await fetch(), filename });
    } catch (err) {
      const message =
        err instanceof ApiError ? err.message : t('The file could not be made. Try again.');
      this.toasts.error(message, t('Download failed'));
    } finally {
      this.downloading.set(null);
    }
  }
}
