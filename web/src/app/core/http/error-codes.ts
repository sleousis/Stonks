import type { ErrorCodeInfo } from './error-codes.gen';

type ErrorCodes = Readonly<Record<string, ErrorCodeInfo>>;

/**
 * The API's list of problem codes with what each means and what to do
 * (REQ-API-ERR-6). It is its own lazy chunk, so the first page does not wait
 * for it: the app asks for it once the first screen is up (`app.ts`), and a
 * failure that comes earlier asks for it at once. Until it is here a failure
 * says what to do from its status alone (`next-step.ts`).
 */
let known: ErrorCodes | null = null;
let loading: Promise<void> | null = null;

/** Fetches the list once; a load that failed (offline) is tried again on the next call. Never throws. */
export function loadErrorCodes(
  read: () => Promise<{ ERROR_CODES: ErrorCodes }> = () => import('./error-codes.gen'),
): Promise<void> {
  if (known) return Promise.resolve();
  loading ??= read()
    .then(
      (m) => keepErrorCodes(m.ERROR_CODES),
      () => undefined,
    )
    .finally(() => (loading = null));
  return loading;
}

/** The list to use from now on; null forgets it (specs). */
export function keepErrorCodes(codes: ErrorCodes | null): void {
  known = codes;
}

/** Whether the list is here. When it is not, asks for it. */
export function errorCodesReady(): boolean {
  if (known) return true;
  void loadErrorCodes();
  return false;
}

/** What the API says about a code; undefined for an unknown one, or before the list is here. */
export function errorCode(code: string | null | undefined): ErrorCodeInfo | undefined {
  return code ? known?.[code] : undefined;
}
