import { Injectable } from '@angular/core';

import { ApiError, toApiError } from '../core/http/api-error';
import { SILENT_HEADERS } from '../core/http/interceptors';
import { allItems, unwrap } from './api-call';
import {
  checkAccountDeletion,
  deleteMyAccount,
  getMyQuotas,
  listDataExports,
  requestDataExport,
} from './generated/sdk/account.gen';
import type {
  ConsentView,
  DeletionCheckView,
  ExportView,
  LegalDocumentView,
  QuotaUseView,
  SignupAcceptedView,
  SignupConfigView,
  SignupRequest as GeneratedSignupRequest,
} from './models';

/*
 * The open sign-up contract (docs/design/open-signup.md, section 8.5), as
 * the pages name it. Each type is the generated one under a page-sized
 * name, so a generator change only touches this file.
 */

export type SignupConfig = SignupConfigView;
export type SignupMode = SignupConfigView['mode'];
export type CaptchaProvider = SignupConfigView['captcha']['provider'];
export type LegalKind = LegalDocumentView['kind'];
export type LegalText = LegalDocumentView & { title?: string };
export type SignupRequest = GeneratedSignupRequest;
export type SignupAnswer = SignupAcceptedView;
/** `POST /api/auth/signup/verify`: confirmed, or now waiting for an admin. */
export interface VerifyAnswer {
  status: 'verified' | 'awaiting_approval';
}
export type { ConsentView };
/** A notice still to accept: its kind and the version that is current. */
export interface ConsentItem {
  kind: LegalKind;
  version: number;
}
export type QuotaUse = QuotaUseView;
export type AccountExport = ExportView;
export type ExportStatus = ExportView['status'];
export type DeletionCheck = DeletionCheckView;

/**
 * Await an SDK call like `unwrap`, keeping a `Retry-After` header on the
 * error (`problem.retry_after`, in seconds): a rate limit says how many
 * minutes are left (D9).
 */
export async function unwrapWithRetry<
  R extends { data?: unknown; error?: unknown; response?: unknown },
>(request: Promise<R>): Promise<Exclude<R['data'], undefined>> {
  const result = await request;
  if (result.error === undefined) return result.data as Exclude<R['data'], undefined>;
  const err = toApiError(result.error, result.response);
  const retry = retryAfter(result.response);
  if (retry === null) throw err;
  throw new ApiError(err.status, err.title, err.message, err.fieldErrors, err.code, err.nextStep, {
    ...err.problem,
    retry_after: retry,
  });
}

/** Seconds from a `Retry-After` header (seconds or an HTTP date), else null. */
function retryAfter(response: unknown): number | null {
  const headers = (response as { headers?: { get?: (name: string) => string | null } })?.headers;
  const raw = typeof headers?.get === 'function' ? headers.get('Retry-After') : null;
  if (!raw) return null;
  const seconds = Number(raw);
  if (Number.isFinite(seconds)) return seconds;
  const at = Date.parse(raw);
  return Number.isNaN(at) ? null : Math.max(0, Math.round((at - Date.now()) / 1000));
}

/** The notices still due, from the consent list the API returns. */
export function dueConsents(list: readonly ConsentView[]): ConsentItem[] {
  return list.filter((c) => c.due).map(({ kind, version }) => ({ kind, version }));
}

/**
 * Your own account (`/api/account/*`): quotas, the data export and
 * deleting the account. Creating an export and deleting the account need a
 * fresh second factor; the session interceptor asks for it.
 */
@Injectable({ providedIn: 'root' })
export class AccountService {
  quotas() {
    return unwrap(getMyQuotas());
  }

  exports() {
    return allItems((query) => unwrap(listDataExports({ query })));
  }

  /** Silent: Your data says when the day's export is used up. */
  startExport() {
    return unwrapWithRetry(requestDataExport({ headers: SILENT_HEADERS }));
  }

  /** An authenticated download: the session cookie rides along, never a link by email. */
  downloadUrl(exportId: string): string {
    return `/api/account/exports/${encodeURIComponent(exportId)}/download`;
  }

  /** What would stop deletion now: the last admin, or live portfolios (D21, D22). */
  deletionCheck() {
    return unwrap(checkAccountDeletion({ headers: SILENT_HEADERS }));
  }

  /** Silent: the delete dialog explains a refusal (last admin, a live portfolio) itself. */
  deleteAccount(password: string) {
    return unwrap(
      deleteMyAccount({ body: { confirm: 'DELETE', password }, headers: SILENT_HEADERS }),
    );
  }
}
