import { Injectable, signal } from '@angular/core';

import type { TradeToExplain } from './flow-live';

/**
 * "Why did it buy this?" from the Test tab to the Build tab: the result of
 * a test asks, and the Build tab shows the decision with its path lit
 * (REQ-FLOW-TRACE-2). Provide it on the draft page, beside the
 * {@link FlowEditor}.
 */
@Injectable()
export class FlowWhy {
  /** The trade to explain, until the Build tab takes it. */
  readonly asked = signal<TradeToExplain | null>(null);

  ask(trade: TradeToExplain): void {
    this.asked.set(trade);
  }
}
