import { Injectable, inject } from '@angular/core';

import { SILENT_HEADERS } from '../core/http/interceptors';
import { PortfolioContextService } from '../core/portfolio/portfolio-context.service';
import { toApiError } from '../core/http/api-error';

import { unwrap } from './api-call';
import { getFxRate } from './generated/sdk/fx.gen';
import {
  downloadTaxFile,
  exportTaxDividends,
  exportTaxGains,
  exportTaxLots,
  exportTaxPack,
  getTaxDividendYear,
  getTaxSettings,
  getTaxYear,
  getTaxYearData,
  listTaxFiles,
  listTaxLotPicks,
  previewTaxSettings,
  previewTradeTax,
  rebuildTaxYear,
  setTaxLotPicks,
  updateTaxSettings,
} from './generated/sdk/tax.gen';
import type { LotPicksUpdate, TaxSettingsUpdate } from './generated/types.gen';

/** CSV routes need the raw bytes (see ExportsService). */
const AS_BLOB = { responseType: 'blob' } as object;

/**
 * The picked portfolio's base currency and tax settings, its specific-lot
 * picks, the tax CSVs (realized gains and dividends per year, open lots on
 * a day), and the FX rate the system converts with.
 */
@Injectable({ providedIn: 'root' })
export class TaxService {
  private readonly ctx = inject(PortfolioContextService);

  settings() {
    return unwrap(getTaxSettings({ query: this.ctx.query() }));
  }

  // The writes are silent: the form shows the message itself (REQ-BOOKS-ST-5).
  updateSettings(body: TaxSettingsUpdate) {
    return unwrap(updateTaxSettings({ query: this.ctx.query(), body, headers: SILENT_HEADERS }));
  }

  /** The past sales and yearly estimates a change computes anew. Saves nothing. */
  previewSettings(change: TaxSettingsUpdate) {
    return unwrap(
      previewTaxSettings({ query: { ...this.ctx.query(), ...change }, headers: SILENT_HEADERS }),
    );
  }

  picks(sellFillId?: number) {
    return unwrap(
      listTaxLotPicks({ query: { ...this.ctx.query(), sell_fill_id: sellFillId ?? null } }),
    );
  }

  setPicks(body: LotPicksUpdate) {
    return unwrap(setTaxLotPicks({ query: this.ctx.query(), body, headers: SILENT_HEADERS }));
  }

  /** What a trade would realise now: lots, gain, estimated tax, wash sale warning. */
  preview(
    ticker: string,
    side: 'buy' | 'sell',
    quantity: number,
    price?: number | null,
    portfolioId?: string | null,
  ) {
    const portfolio = portfolioId ? { portfolio_id: portfolioId } : this.ctx.query();
    return unwrap(
      previewTradeTax({
        query: { ...portfolio, ticker, side, quantity, price: price ?? null },
        headers: SILENT_HEADERS,
      }),
    );
  }

  /** Gains realised this year (or `year`) and the estimated tax on them. */
  year(year?: number) {
    return unwrap(getTaxYear({ query: { ...this.ctx.query(), year: year ?? null } }));
  }

  /** The year's dividends and, under cy, the Special Defence Contribution. */
  dividendYear(year?: number) {
    return unwrap(getTaxDividendYear({ query: { ...this.ctx.query(), year: year ?? null } }));
  }

  /** Which exchange rates and corporate actions the year's files use. */
  yearData(year: number) {
    return unwrap(getTaxYearData({ query: { ...this.ctx.query(), year } }));
  }

  /** Make a closed year's files use today's data. The earlier files stay. */
  rebuildYear(year: number) {
    return unwrap(
      rebuildTaxYear({ query: { ...this.ctx.query(), year }, headers: SILENT_HEADERS }),
    );
  }

  /** The tax files of `year` made so far, newest first. */
  files(year: number) {
    return unwrap(listTaxFiles({ query: { ...this.ctx.query(), year, limit: 100 } }));
  }

  /** An earlier file exactly as it was made. */
  file(id: number): Promise<Blob> {
    return csvBlob(downloadTaxFile({ path: { file_id: id }, query: this.ctx.query(), ...AS_BLOB }));
  }

  fxRate(base: string, quote: string, day?: string) {
    return unwrap(getFxRate({ query: { base, quote, day: day ?? null } }));
  }

  /** The year's CSV, `gains` or `dividends`, as a blob to save. */
  download(kind: 'gains' | 'dividends', year: number): Promise<Blob> {
    const query = { ...this.ctx.query(), year };
    return csvBlob(
      kind === 'gains'
        ? exportTaxGains({ query, ...AS_BLOB })
        : exportTaxDividends({ query, ...AS_BLOB }),
    );
  }

  /** The year's gains, dividends, open lots, fees and interest as one ZIP. */
  pack(year: number): Promise<Blob> {
    return csvBlob(exportTaxPack({ query: { ...this.ctx.query(), year }, ...AS_BLOB }));
  }

  /** The lots still open at the end of `asOf` (YYYY-MM-DD, default today) as CSV. */
  openLots(asOf?: string): Promise<Blob> {
    return csvBlob(
      exportTaxLots({ query: { ...this.ctx.query(), as_of: asOf ?? null }, ...AS_BLOB }),
    );
  }
}

async function csvBlob(request: Promise<unknown>): Promise<Blob> {
  const result = (await request) as { data?: unknown; error?: unknown; response?: unknown };
  if (result.error !== undefined) {
    let body = result.error;
    if (body instanceof Blob) {
      const text = await body.text();
      try {
        body = JSON.parse(text);
      } catch {
        body = text;
      }
    }
    throw toApiError(body, result.response);
  }
  const data = result.data;
  return data instanceof Blob
    ? data
    : new Blob([typeof data === 'string' ? data : ''], { type: 'text/csv' });
}
