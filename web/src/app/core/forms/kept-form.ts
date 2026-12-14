import { jsonCodec, removeStored } from '../storage/stored';

/** What was typed on one page when the session ended (`FormKeeperService`). */
export interface KeptForm {
  userId: string;
  /** The page's path, without the query. */
  path: string;
  at: number;
  fields: KeptField[];
}

export interface KeptField {
  key: string;
  value: string;
  checked?: boolean;
}

/** In this tab's storage only: closing the tab forgets it. */
export const KEPT_FORM_KEY = 'stonks.keptForm';

export const KEPT_FORM = jsonCodec<KeptForm>((v) => {
  const f = v as Partial<KeptForm> | null;
  if (!f || typeof f.userId !== 'string' || typeof f.path !== 'string') return undefined;
  if (typeof f.at !== 'number' || !Array.isArray(f.fields)) return undefined;
  const fields = f.fields.filter(
    (x): x is KeptField => typeof x?.key === 'string' && typeof x?.value === 'string',
  );
  return { userId: f.userId, path: f.path, at: f.at, fields };
});

/** The person chose to sign out: nothing waits for them on this device. */
export function forgetKeptForm(): void {
  removeStored(KEPT_FORM_KEY, 'session');
}
