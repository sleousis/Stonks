import type { VersionView } from '../api/models';

/** "Stonks 1.0.0 · abc1234 (#112)" for the footer and the Health page. */
export function versionText(v: VersionView | null | undefined): string {
  if (!v) return '';
  const parts = [`Stonks ${v.version}`];
  if (v.short_sha) parts.push(v.pr ? `${v.short_sha} (#${v.pr})` : v.short_sha);
  return parts.join(' · ');
}
