/**
 * The installed app's share target (CHAT-PHONE-12). The manifest's
 * `share_target` opens `/assistant` with these query params when someone
 * shares text or a link from another app. The page turns them into the new
 * chat's draft, so nothing is sent until the person presses Send.
 *
 * Shared files (a screenshot) need a POST that only a custom service worker
 * can take, so this target takes text and links only.
 */
export const SHARE_PARAMS = {
  title: 'share_title',
  text: 'share_text',
  url: 'share_url',
} as const;

/** The most shared text a draft takes. */
export const SHARE_MAX_CHARS = 20_000;

type Params = Record<string, unknown>;

function first(v: unknown): string {
  const one = Array.isArray(v) ? v[0] : v;
  return typeof one === 'string' ? one.trim() : '';
}

/** The draft text for a share, or null when the URL carries no share. */
export function sharedText(params: Params): string | null {
  const title = first(params[SHARE_PARAMS.title]);
  const text = first(params[SHARE_PARAMS.text]);
  const url = first(params[SHARE_PARAMS.url]);
  const parts = [title, text];
  if (url && !text.includes(url)) parts.push(url);
  const out = parts.filter(Boolean).join('\n');
  return out ? out.slice(0, SHARE_MAX_CHARS) : null;
}

/** Whether the URL carries any share param (to strip them after reading). */
export function hasShareParams(params: Params): boolean {
  return Object.values(SHARE_PARAMS).some((k) => k in params);
}

/** A share goes under any unsent text, never over it. */
export function mergeShared(draft: string, shared: string): string {
  return draft.trim() ? `${draft}\n\n${shared}` : shared;
}
