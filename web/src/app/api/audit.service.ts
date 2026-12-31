import { Injectable } from '@angular/core';

import { toApiError } from '../core/http/api-error';
import { unwrap } from './api-call';
import {
  exportAuditLog,
  getAuditFacets,
  listAuditLog,
  listMySecurityHistory,
  listPortfolioAudit,
} from './generated/sdk/audit.gen';

/** The audit log filters (REQ-UX-AUDIT-2); empty means any. */
export interface AuditFilters {
  userId?: string | null;
  /** An exact action, or a prefix ending in `.` such as `auth.`. */
  action?: string | null;
  targetKind?: string | null;
  targetId?: string | null;
  /** First and last day, `YYYY-MM-DD`, UTC. */
  since?: string | null;
  until?: string | null;
}

/** The query the API takes, without empty fields. */
export function auditQuery(f: AuditFilters): Record<string, string> {
  const pairs: [string, string | null | undefined][] = [
    ['user_id', f.userId],
    ['action', f.action],
    ['target_kind', f.targetKind],
    ['target_id', f.targetId],
    ['since', f.since],
    ['until', f.until],
  ];
  const out: Record<string, string> = {};
  for (const [key, value] of pairs) {
    const v = value?.trim();
    if (v) out[key] = v;
  }
  return out;
}

const AS_BLOB = { responseType: 'blob' } as object;

/**
 * The admin audit log: one page at a time, the filter choices, and the CSV
 * of every matching row. Admins only; the API checks the role too.
 */
@Injectable({ providedIn: 'root' })
export class AuditService {
  page(filters: AuditFilters, limit: number, offset: number) {
    return unwrap(listAuditLog({ query: { ...auditQuery(filters), limit, offset } }));
  }

  facets() {
    return unwrap(getAuditFacets());
  }

  /** Your own security history, newest first (REQ-ACCT-AUD-4). */
  mine(limit: number, offset: number) {
    return unwrap(listMySecurityHistory({ query: { limit, offset } }));
  }

  /** One of your portfolios' recorded changes, newest first (REQ-ACCT-AUD-5). */
  portfolio(portfolioId: string, limit: number, offset: number) {
    return unwrap(
      listPortfolioAudit({ path: { portfolio_id: portfolioId }, query: { limit, offset } }),
    );
  }

  async exportCsv(filters: AuditFilters): Promise<{ blob: Blob; filename: string }> {
    const result = (await exportAuditLog({ query: auditQuery(filters), ...AS_BLOB })) as {
      data?: unknown;
      error?: unknown;
      response?: unknown;
    };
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
    const blob =
      data instanceof Blob
        ? data
        : new Blob([typeof data === 'string' ? data : ''], { type: 'text/csv' });
    const day = new Date().toISOString().slice(0, 10);
    return { blob, filename: `stonks-audit-${day}.csv` };
  }
}
