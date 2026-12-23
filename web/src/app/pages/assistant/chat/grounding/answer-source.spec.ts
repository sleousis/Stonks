import type { Grounding } from '../../../../api/assistant-events';
import type { ChatMessage, ToolRow } from '../chat-state';
import { dayMonth } from '../message-time';
import { answerSource } from './answer-source';

/**
 * REQ-UX-XAREA-6 (console side): an answer about a security or a strategy
 * action says where its data came from, how old it is, and that it is not
 * advice, in one line under the answer.
 */
describe('answerSource', () => {
  const zone = 'UTC';
  const at = Date.UTC(2026, 11, 4, 21, 0);
  const grounding = (over: Partial<Grounding> = {}): Grounding =>
    ({
      messageId: 1,
      state: 'checked',
      figures: [
        {
          text: '$190',
          occurrence: 0,
          status: 'verified',
          source: { toolCallId: 'c1', tool: 'get_prices', key: 'AAPL.US', asOf: at },
        },
      ],
      asOf: { oldest: at, newest: at },
      stale: null,
      notChecked: [],
      mostlyUnverified: false,
      memoryClaims: [],
      ...over,
    }) as Grounding;
  const message = (over: Partial<ChatMessage> = {}): ChatMessage =>
    ({
      key: 'm:1',
      id: 1,
      role: 'assistant',
      createdAt: at,
      streaming: false,
      parts: [{ kind: 'text', messageId: 1, text: 'AAPL closed at $190.', streaming: false }],
      ending: 'answered',
      error: null,
      grounding: grounding(),
      outcome: null,
      notices: [],
      info: { tools: ['get_prices'] },
      ...over,
    }) as ChatMessage;
  const tool = (over: Partial<ToolRow> = {}): ToolRow => ({
    id: 'c1',
    name: 'propose_order',
    args: '{}',
    result: null,
    meta: null,
    startedAt: at,
    endedAt: at,
    widgets: [],
    orderIds: [],
    ...over,
  });

  it('names the source and the as-of day of an answer built on market data, and says it is not advice', () => {
    expect(answerSource(message(), {}, zone)).toBe(
      `Source: Stonks data (Get prices), as of ${dayMonth(at, zone)}. Not financial advice.`,
    );
  });

  it('names a tool by the label on its row', () => {
    const row = tool({ name: 'get_prices', meta: { label: 'Read prices' } as ToolRow['meta'] });
    expect(answerSource(message(), { c1: row }, zone)).toContain(
      'Stonks data (Read prices), as of',
    );
  });

  it('says it once when the answer already carries the not-advice notice', () => {
    const m = message({ notices: [{ kind: 'disclaimer' } as ChatMessage['notices'][number]] });
    expect(answerSource(m, {}, zone)).toBe(
      `Source: Stonks data (Get prices), as of ${dayMonth(at, zone)}.`,
    );
  });

  it('marks a suggested order as not advice even with no figures', () => {
    const m = message({
      grounding: null,
      info: null,
      parts: [
        { kind: 'text', messageId: 1, text: 'A draft to buy 10 AAPL.', streaming: false },
        { kind: 'tools', ids: ['c1'] },
      ],
    });
    expect(answerSource(m, { c1: tool({ orderIds: ['d1'] }) }, zone)).toBe('Not financial advice.');
  });

  it('says nothing under small talk, a running answer or a failed one', () => {
    const chat = message({ grounding: null, info: null });
    expect(answerSource(chat, {}, zone)).toBeNull();
    expect(answerSource(message({ streaming: true }), {}, zone)).toBeNull();
    expect(
      answerSource(
        message({ error: { code: 'model_down', message: 'x', partialKept: false } as never }),
        {},
        zone,
      ),
    ).toBeNull();
  });
});
