import {
  ChangeDetectionStrategy,
  Component,
  booleanAttribute,
  computed,
  inject,
  input,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { SessionService } from '../../core/auth/session.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { haltBlockedText, haltKindText, startedText } from '../../core/halts/halt-view';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';

/**
 * The halt on a portfolio, at the top of a page that could act on it
 * (REQ-UX-STATE-4): that trading is stopped, who it covers, why, since when
 * and who started it. Nothing shows while the portfolio trades.
 *
 * Without `portfolioId` it speaks for the portfolio picked in the rail. An
 * action the halt blocks says the same words: `HaltStateService.holding()`
 * and `haltBlockedText()`.
 *
 *   <app-halt-note />
 */
@Component({
  selector: 'app-halt-note',
  imports: [RouterLink, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (note(); as n) {
      <div class="callout" data-tone="error" role="status">
        <p class="callout-title">{{ n.title }}</p>
        <p>{{ n.text }}</p>
        @if (approvals()) {
          <p>{{ 'You can still approve. The orders wait and go out once trading resumes.' | t }}</p>
        }
        <a class="text-link link" routerLink="/ops/halts">{{ 'See the stop' | t }}</a>
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .callout {
      margin-bottom: var(--space-5);
      overflow-wrap: anywhere;
    }
    .link {
      display: inline-flex;
      align-items: center;
      min-height: var(--touch-min);
    }
  `,
})
export class HaltNote {
  private readonly halts = inject(HaltStateService);
  private readonly ctx = inject(PortfolioContextService);
  private readonly session = inject(SessionService);

  /** The portfolio the page acts on, when it is not the picked one. */
  readonly portfolioId = input<string | null>(null);
  /** Beside orders that wait for an approval: approving stays open, sending waits. */
  readonly approvals = input(false, { transform: booleanAttribute });

  protected readonly note = computed(() => {
    const id = this.portfolioId() ?? this.ctx.current()?.id ?? null;
    if (!id) return null;
    const h = this.halts.onPortfolio()(id);
    if (!h) return null;
    const name = this.ctx.options().find((p) => p.id === id)?.name ?? t('this portfolio');
    const meId = this.session.me()?.user_id ?? null;
    return {
      title: haltBlockedText(h, name),
      text: t('{scope}: {kind}. Reason: {reason}. Since {since}.', {
        scope: this.halts.scopeText()(h),
        kind: haltKindText(h.kind),
        reason: (h.reason ?? '').trim().replace(/\.$/, '') || t('none given'),
        since: startedText(h, meId),
      }),
    };
  });
}
