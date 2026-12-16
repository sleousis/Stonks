import type {
  AssistantStreamEvent,
  SuggestedOrder,
  SuggestedOrderStatus,
} from '../../../api/assistant-events';

/** How often an open chat reads its suggested orders' statuses (CHAT-GENUI-19: within 5 s). */
export const ORDER_POLL_MS = 3000;

/** Statuses that never change again: a card in one of these is not read any more. */
const SETTLED: ReadonlySet<SuggestedOrderStatus> = new Set<SuggestedOrderStatus>([
  'rejected',
  'expired',
  'withdrawn',
  'voided',
  'filled',
  'cancelled',
]);

/** The drafts whose card can still change: waiting, approved or working at the broker. */
export function watchedDraftIds(orders: Record<string, SuggestedOrder>): string[] {
  return Object.values(orders)
    .filter((o) => !SETTLED.has(o.status))
    .map((o) => o.draftId);
}

/**
 * The status changes a read found, as the same order_status events the stream
 * sends, so one reducer updates the card. Seq 0: they never move the stream's
 * position. Unknown drafts and unchanged statuses give no event.
 */
export function orderStatusEvents(
  orders: Record<string, SuggestedOrder>,
  fresh: readonly { draftId: string; status: SuggestedOrderStatus }[],
  at: number,
): AssistantStreamEvent[] {
  return fresh
    .filter((f) => orders[f.draftId] && orders[f.draftId].status !== f.status)
    .map((f) => ({
      type: 'CUSTOM' as const,
      name: 'stonks.order_status' as const,
      seq: 0,
      timestamp: at,
      value: { draftId: f.draftId, status: f.status, at },
    }));
}
