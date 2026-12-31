import { HttpHeaders, HttpResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';

import { PortfolioContextService } from '../core/portfolio/portfolio-context.service';
import { toApiError } from '../core/http/api-error';
import {
  exportCashFlows,
  exportFills,
  exportJournal,
  exportLabTrials,
  exportOrders,
  exportPeriodReport,
  exportPnl,
  exportPositions,
  exportRoundTrips,
  exportSnapshots,
  exportUniverseHistory,
  exportUniverseMembers,
} from './generated/sdk/exports.gen';
import { exportStrategyHistory, exportStrategyInventory } from './generated/sdk/strategies.gen';

export type ExportKind =
  | 'orders'
  | 'fills'
  | 'journal'
  | 'round-trips'
  | 'snapshots'
  | 'pnl'
  | 'period-report'
  | 'positions'
  | 'cash-flows'
  | 'lab-trials'
  | 'strategy-inventory'
  | 'strategy-history'
  | 'universe-members'
  | 'universe-history';

export type ExportFormat = 'csv' | 'json';

export interface ExportOptions {
  runId?: string;
  since?: string;
  /** The month, quarter or year of a `period-report` file. */
  period?: string;
  /** The strategy of a `strategy-history` file, and its format. */
  strategyId?: string;
  format?: ExportFormat;
  /** The universe of a `universe-members` or `universe-history` file, and the members' day. */
  universeId?: string;
  asOf?: string;
}

/**
 * The generated client asks Angular for JSON by default. CSV routes need the
 * raw bytes, so each call passes `responseType: 'blob'`, which the client
 * hands to `HttpRequest` untouched.
 */
const AS_BLOB = { responseType: 'blob' } as object;

/** A file ready to save. */
export interface CsvFile {
  blob: Blob;
  filename: string;
  /** Set when the row cap cut the file: the rows kept (the newest) and the days they span. */
  cut?: { rows: number; first: string; last: string };
}

/**
 * CSV downloads of the picked portfolio (orders, fills, journal, round
 * trips, snapshots, P&L, positions, cash flows, period reports), of the lab's trial results,
 * of a universe's members and spans, and an admin's files of the strategies (the inventory, one strategy's history). They ride on
 * the session like any other call, then the page saves the blob.
 */
@Injectable({ providedIn: 'root' })
export class ExportsService {
  private readonly ctx = inject(PortfolioContextService);

  async download(kind: ExportKind, options: ExportOptions = {}) {
    const portfolio = this.ctx.query();
    let got: Unwrapped;
    switch (kind) {
      case 'orders':
        got = await unwrapBlob(exportOrders({ query: portfolio, ...AS_BLOB }));
        break;
      case 'fills':
        got = await unwrapBlob(exportFills({ query: portfolio, ...AS_BLOB }));
        break;
      case 'journal':
        got = await unwrapBlob(exportJournal({ query: portfolio, ...AS_BLOB }));
        break;
      case 'round-trips':
        got = await unwrapBlob(exportRoundTrips({ query: portfolio, ...AS_BLOB }));
        break;
      case 'snapshots':
        got = await unwrapBlob(exportSnapshots({ query: portfolio, ...AS_BLOB }));
        break;
      case 'pnl':
        got = await unwrapBlob(
          exportPnl({ query: { ...portfolio, since: options.since ?? null }, ...AS_BLOB }),
        );
        break;
      case 'period-report':
        got = await unwrapBlob(
          exportPeriodReport({
            query: { ...portfolio, period: options.period ?? '' },
            ...AS_BLOB,
          }),
        );
        break;
      case 'positions':
        got = await unwrapBlob(exportPositions({ query: portfolio, ...AS_BLOB }));
        break;
      case 'cash-flows':
        got = await unwrapBlob(exportCashFlows({ query: portfolio, ...AS_BLOB }));
        break;
      case 'lab-trials':
        got = await unwrapBlob(
          exportLabTrials({ query: { run_id: options.runId ?? null }, ...AS_BLOB }),
        );
        break;
      case 'strategy-inventory':
        got = await unwrapBlob(exportStrategyInventory({ ...AS_BLOB }));
        break;
      case 'strategy-history':
        got = await unwrapBlob(
          exportStrategyHistory({
            path: { strategy_id: options.strategyId ?? '' },
            query: { format: options.format ?? 'csv' },
            ...AS_BLOB,
          }),
        );
        break;
      case 'universe-members':
        got = await unwrapBlob(
          exportUniverseMembers({
            query: { universe_id: options.universeId ?? '', as_of: options.asOf || null },
            ...AS_BLOB,
          }),
        );
        break;
      case 'universe-history':
        got = await unwrapBlob(
          exportUniverseHistory({ query: { universe_id: options.universeId ?? '' }, ...AS_BLOB }),
        );
        break;
    }
    const book = portfolio.portfolio_id ?? 'mine';
    const own = options.period ? `${book}-${options.period}` : book;
    const scope = fileScope(kind, options) ?? own;
    const name = csvName(kind, scope);
    const fallback = options.format === 'json' ? name.replace(/\.csv$/, '.json') : name;
    const file: CsvFile = {
      blob: asBlob(got.data),
      filename: attachmentName(got.headers) ?? fallback,
    };
    const cut = cutOf(got.headers);
    if (cut) file.cut = cut;
    return file;
  }
}

interface Unwrapped {
  data: unknown;
  headers: HttpHeaders | null;
}

/**
 * Like `unwrap`, but a failed blob request carries its problem details as a
 * Blob: read it back as JSON so the error says what went wrong. A good one
 * keeps the response headers (file name, cut).
 */
async function unwrapBlob(
  request: Promise<{ data?: unknown; error?: unknown; response?: unknown }>,
): Promise<Unwrapped> {
  const result = await request;
  if (result.error === undefined) {
    const response = result.response;
    const headers = response instanceof HttpResponse ? response.headers : null;
    return { data: result.data, headers };
  }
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

/** The server's file name from `Content-Disposition`, when it sent one. */
function attachmentName(headers: HttpHeaders | null): string | null {
  const match = /filename="([^"]+)"/.exec(headers?.get('Content-Disposition') ?? '');
  return match ? match[1] : null;
}

/** REQ-BOOKS-X-14: the server marks a file the row cap cut. */
function cutOf(headers: HttpHeaders | null): CsvFile['cut'] | null {
  const rows = Number(headers?.get('X-Export-Cut') ?? NaN);
  const [first, last] = (headers?.get('X-Export-Range') ?? '').split('/');
  if (!Number.isFinite(rows) || !first || !last) return null;
  return { rows, first, last };
}

function asBlob(data: unknown): Blob {
  if (data instanceof Blob) return data;
  return new Blob([typeof data === 'string' ? data : ''], { type: 'text/csv' });
}

/** What the file is about, when it is not a portfolio. */
function fileScope(kind: ExportKind, options: ExportOptions): string | null {
  if (kind === 'lab-trials') return options.runId ?? 'all';
  if (kind === 'strategy-inventory') return 'all';
  if (kind === 'universe-members' || kind === 'universe-history')
    return options.universeId ?? 'all';
  return kind === 'strategy-history' ? (options.strategyId ?? 'all') : null;
}

/** `stonks-orders-mine-2026-09-27.csv`, like the server's own name. */
export function csvName(kind: ExportKind, scope: string, today = new Date()): string {
  const safe = scope.replace(/[^A-Za-z0-9_-]/g, '-').slice(0, 64) || 'all';
  const day = today.toISOString().slice(0, 10);
  return `stonks-${kind}-${safe}-${day}.csv`;
}
