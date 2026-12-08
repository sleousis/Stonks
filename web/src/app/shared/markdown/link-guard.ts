import { Directive, inject } from '@angular/core';
import { Router } from '@angular/router';

import { ConfirmService } from '../../core/confirm/confirm.service';
import { t } from '../../core/i18n/translate';
import { isAppPath, safeHref } from './sanitize';

export type LinkDecision =
  | { kind: 'internal'; path: string }
  | { kind: 'external'; url: string; host: string; showFull: boolean }
  | { kind: 'blocked' };

/** What a click on a rendered link may do (CHAT-SAFE-15, CHAT-SAFE-16). */
export function linkDecision(raw: string | null): LinkDecision {
  const href = safeHref(raw);
  if (href === null) return { kind: 'blocked' };
  if (isAppPath(href)) return { kind: 'internal', path: href };
  try {
    const url = new URL(href);
    return {
      kind: 'external',
      url: url.href,
      host: url.protocol === 'mailto:' ? url.pathname : url.host,
      showFull: url.search.length > 0 || url.hash.length > 0,
    };
  } catch {
    return { kind: 'blocked' };
  }
}

/**
 * Put on the element that holds rendered answers. Every link click is
 * caught: in-app paths go through the router, an external link opens only
 * after one confirm that names the site (and the full address when it has a
 * query or fragment). Nothing in model output navigates or downloads by itself.
 */
@Directive({
  selector: '[appLinkGuard]',
  host: { '(click)': 'onClick($event)', '(auxclick)': 'onClick($event)' },
})
export class LinkGuard {
  private readonly router = inject(Router);
  private readonly confirm = inject(ConfirmService);

  async onClick(event: MouseEvent): Promise<void> {
    const target = event.target as Element | null;
    const anchor = target?.closest?.('a');
    if (!anchor) return;
    event.preventDefault();
    const decision = linkDecision(anchor.getAttribute('href'));
    if (decision.kind === 'internal') {
      await this.router.navigateByUrl(decision.path);
      return;
    }
    if (decision.kind !== 'external') return;
    const ok = await this.confirm.confirm({
      title: t('Open {host}?', { host: decision.host }),
      message: decision.showFull
        ? t('This leaves Stonks for {url}', { url: decision.url })
        : t('This leaves Stonks for {host}.', { host: decision.host }),
      confirmLabel: t('Open site'),
      cancelLabel: t('Stay here'),
    });
    if (ok) globalThis.open?.(decision.url, '_blank', 'noopener,noreferrer');
  }
}
