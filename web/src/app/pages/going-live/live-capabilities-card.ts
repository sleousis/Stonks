import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';

import { LiveService } from '../../api/live.service';
import type { BrokerCapabilitiesView } from '../../api/models';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { brokerWhy } from './broker-why';

/** How many needed capabilities the broker lacks. */
export function missingCount(v: Pick<BrokerCapabilitiesView, 'capabilities'>): number {
  return v.capabilities.filter((c) => !c.available).length;
}

/**
 * What a live portfolio needs from its broker (REQ-EXEC-BRK-18): account
 * balances, the what-if margin preview, quotes, borrow and executions, by
 * its account profile. One the broker lacks reads "Not available at this
 * broker" with what happens to opening orders, since each rule that needs
 * it refuses opens instead of being skipped.
 */
@Component({
  selector: 'app-live-capabilities-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusPill, ErrorState, LoadingState, TranslatePipe],
  templateUrl: './live-capabilities-card.html',
  styleUrl: './live-capabilities-card.scss',
})
export class LiveCapabilitiesCard {
  private readonly live = inject(LiveService);

  readonly portfolioId = input.required<string>();

  protected readonly view = resource({
    params: () => ({ id: this.portfolioId() }),
    loader: ({ params }) => this.live.capabilities(params.id),
  });

  protected readonly brokerWhy = brokerWhy;
  protected readonly missing = computed(() =>
    this.view.hasValue() ? missingCount(this.view.value()) : 0,
  );
}
