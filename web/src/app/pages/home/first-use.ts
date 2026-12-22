import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';
import { RouterLink } from '@angular/router';

import { MarketService } from '../../api/market.service';
import { SessionService } from '../../core/auth/session.service';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { EmptyState, LoadingState } from '../../shared/ui/states';

interface NextStep {
  message: string;
  action: string;
  link: string;
}

/**
 * Today for someone with no portfolio, no follow and nothing waiting
 * (REQ-UX-TODAY-10): the next step in one sentence with one action, in
 * place of cards that would all be empty. The step that comes first is the
 * one this person can take: whoever may load data loads the prices on an
 * empty install, everyone else follows a strategy, a reader reads.
 */
@Component({
  selector: 'app-first-use',
  imports: [EmptyState, LoadingState, RouterLink, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="first-use" aria-labelledby="first-use-title">
      <h2 id="first-use-title" class="visually-hidden">{{ 'Your next step' | t }}</h2>
      @if (step(); as s) {
        <app-empty-state [title]="'Start here' | t" [message]="s.message | t">
          <a class="btn btn-primary" [routerLink]="s.link">{{ s.action | t }}</a>
        </app-empty-state>
      } @else {
        <app-loading-state [label]="'Loading your next step' | t" [rows]="2" />
      }
    </section>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
  `,
})
export class FirstUse {
  private readonly session = inject(SessionService);
  private readonly market = inject(MarketService);

  /** Is there any price at all? Asked only of someone who could load them. */
  private readonly canLoad = computed(() => this.session.can('operations.run'));
  private readonly prices = resource({
    params: () => (this.canLoad() ? {} : undefined),
    loader: () => this.market.coverage({ limit: 1 }),
  });

  protected readonly step = computed<NextStep | null>(() => {
    if (this.canLoad()) {
      if (this.prices.isLoading() && !this.prices.hasValue()) return null;
      if (this.prices.hasValue() && this.prices.value().total === 0) {
        return {
          message: msg('There are no prices yet, so load them first and strategies can start.'),
          action: msg('Load prices'),
          link: '/data',
        };
      }
    }
    if (!this.session.can('paper.manage')) {
      return {
        message: msg('You can read every page here, so start with how the strategies are doing.'),
        action: msg('See strategies'),
        link: '/strategies',
      };
    }
    return {
      message: msg(
        'Follow a strategy and its signals show up here. You need no broker and no money.',
      ),
      action: msg('Follow a strategy'),
      link: this.session.can('portfolio.manage') ? '/welcome' : '/strategies',
    };
  });
}
