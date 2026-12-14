import type { LegalKind } from '../../api/account.service';
import { msg } from '../../core/i18n/translate';

/** The documents' names as titles, before the server's text arrives. */
export const LEGAL_TITLES: Readonly<Record<LegalKind, string>> = {
  terms: msg('Terms'),
  privacy: msg('Privacy notice'),
  risk: msg('Risk notice'),
};

/** The public pages under `/legal`: the notices and the contact page. */
export const LEGAL_LINKS: readonly { path: LegalKind | 'contact'; label: string }[] = [
  { path: 'terms', label: LEGAL_TITLES.terms },
  { path: 'privacy', label: LEGAL_TITLES.privacy },
  { path: 'risk', label: LEGAL_TITLES.risk },
  { path: 'contact', label: msg('Contact') },
];
