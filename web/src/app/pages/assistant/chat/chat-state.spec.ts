import type { AssistantStreamEvent } from '../../../api/assistant-events';
import {
  type ChatState,
  addLocalUser,
  answerText,
  fromDetail,
  versionOf,
  initialState,
  prependPage,
  reduce,
  startSentRun,
} from './chat-state';
import { T0, answerScript, ev, order, resetSeq, toolScript, widget } from './testing';

function run(events: AssistantStreamEvent[], start: ChatState = initialState('cnv_1')): ChatState {
  return events.reduce(reduce, start);
}

function withUser(id = 1): ChatState {
  const s = addLocalUser(initialState('cnv_1'), {
    clientMessageId: 'cm-1',
    text: 'How is AAPL?',
    attachmentIds: [],
    contextRefs: [],
    at: T0,
    local: 'sending',
    parentId: null,
  });
  return reduce(
    s,
    ev({
      type: 'CUSTOM',
      name: 'stonks.user_message',
      value: {
        messageId: id,
        clientMessageId: 'cm-1',
        parentId: null,
        text: 'How is AAPL?',
        attachmentIds: [],
        createdAt: T0,
      },
      seq: 0,
    }),
  );
}

describe('chat-state reducer', () => {
  beforeEach(() => resetSeq());

  it('replays a whole answer into one assistant message', () => {
    const s = run(answerScript('trn_1', 1, 2, ['Hello ', 'there.']), withUser());
    expect(s.messages.map((m) => m.role)).toEqual(['user', 'assistant']);
    const answer = s.messages[1];
    expect(answerText(answer)).toBe('Hello there.');
    expect(answer.streaming).toBe(false);
    expect(answer.ending).toBe('answered');
    expect(answer.id).toBe(2);
    expect(s.run).toBeNull();
  });

  it('CHAT-FAIL-4: a replay after reattach never shows text twice', () => {
    const events = answerScript('trn_1', 1, 2, ['A', 'B', 'C']);
    const halfway = run(events.slice(0, 4), withUser());
    const replayed = run(events, halfway);
    expect(answerText(replayed.messages[1])).toBe('ABC');
  });

  it('CHAT-FAIL-23: order follows server seq; stale and duplicate seqs are ignored', () => {
    resetSeq(10);
    const s = reduce(
      withUser(),
      ev({
        type: 'CUSTOM',
        name: 'stonks.queue',
        value: { conversationId: 'cnv_1', hold: null, items: [] },
      }),
    );
    const late = reduce(
      s,
      ev({ type: 'TEXT_MESSAGE_CONTENT', messageId: 2, delta: 'old', seq: 3 }),
    );
    expect(late).toBe(s);
    expect(s.lastSeq).toBe(11);
  });

  it('CHAT-FAIL-23: heartbeats set the clock offset and never move lastSeq', () => {
    const now = Date.now();
    const s = reduce(
      initialState('cnv_1'),
      ev({ type: 'CUSTOM', name: 'stonks.heartbeat', value: { serverTime: now + 90_000 }, seq: 0 }),
    );
    expect(s.offsetMs).toBeGreaterThan(89_000);
    expect(s.offsetMs).toBeLessThan(91_000);
    expect(s.lastSeq).toBe(0);
  });

  it('CHAT-CONV-19: the server echo replaces the optimistic bubble in place', () => {
    const s = withUser(7);
    expect(s.messages).toHaveLength(1);
    expect(s.messages[0].id).toBe(7);
    expect(s.messages[0].local).toBeNull();
    expect(s.messages[0].key).toBe('c:cm-1');
  });

  it('CHAT-STREAM-4: an accepted send starts the run at once, before any stream event', () => {
    // Incident 2026-12-08: the message was accepted (202) but no event had
    // arrived, so the page showed no status and no Stop at all.
    const s = startSentRun(withUser(7), { id: 'trn_1', kind: 'message', status: 'running' }, 7, T0);
    expect(s.run).toMatchObject({ runId: 'trn_1', userMessageId: 7, startedAt: T0 });
    expect(s.status).toBeNull();
    // RUN_STARTED for the same run keeps it; the stream then drives it
    const after = reduce(
      s,
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId: 'trn_1',
        input: { userMessageId: 7, kind: 'message' },
      }),
    );
    expect(after.run?.runId).toBe('trn_1');
    expect(after.messages.filter((m) => m.role === 'assistant')).toHaveLength(1);
  });

  it('a send whose turn already ended, or a running run, is left alone', () => {
    const base = withUser(7);
    expect(startSentRun(base, { id: 't', kind: 'message', status: 'done' }, 7, T0)).toBe(base);
    const running = startSentRun(base, { id: 'a', kind: 'message', status: 'running' }, 7, T0);
    expect(startSentRun(running, { id: 'b', kind: 'message', status: 'running' }, 7, T0)).toBe(
      running,
    );
  });

  it('CHAT-TOOL-1: tool calls become rows with name, args, result, meta and duration', () => {
    const start = run(
      [
        ev({
          type: 'RUN_STARTED',
          threadId: 'cnv_1',
          runId: 'trn_1',
          input: { userMessageId: 1, kind: 'message' },
        }),
      ],
      withUser(),
    );
    const s = run(toolScript('trn_1', 'call_1', 2), start);
    const row = s.tools['call_1'];
    expect(row.name).toBe('get_prices');
    expect(row.args).toBe('{"ticker":"AAPL.US"}');
    expect(row.result).toBe('{"close":189.5}');
    expect(row.meta?.status).toBe('done');
    expect(row.meta?.durationMs).toBe(420);
    expect(s.messages[1].parts).toEqual([{ kind: 'tools', ids: ['call_1'] }]);
  });

  it('interleaves text and tool steps in one answer', () => {
    const s = run(
      [
        ev({
          type: 'RUN_STARTED',
          threadId: 'cnv_1',
          runId: 'trn_1',
          input: { userMessageId: 1, kind: 'message' },
        }),
        ev({ type: 'TEXT_MESSAGE_START', messageId: 2, role: 'assistant', runId: 'trn_1' }),
        ev({ type: 'TEXT_MESSAGE_CONTENT', messageId: 2, delta: 'Checking.', runId: 'trn_1' }),
        ev({ type: 'TEXT_MESSAGE_END', messageId: 2, runId: 'trn_1' }),
        ...toolScript('trn_1', 'call_1', 2),
        ev({ type: 'TEXT_MESSAGE_START', messageId: 3, role: 'assistant', runId: 'trn_1' }),
        ev({
          type: 'TEXT_MESSAGE_CONTENT',
          messageId: 3,
          delta: 'AAPL closed at 189.5.',
          runId: 'trn_1',
        }),
      ],
      withUser(),
    );
    expect(s.messages[1].parts.map((p) => p.kind)).toEqual(['text', 'tools', 'text']);
  });

  it('CHAT-STREAM-7: reasoning streams into its own block with its duration', () => {
    const s = run(
      [
        ev({
          type: 'RUN_STARTED',
          threadId: 'cnv_1',
          runId: 'trn_1',
          input: { userMessageId: 1, kind: 'message' },
        }),
        ev({ type: 'REASONING_START', messageId: 2, runId: 'trn_1' }),
        ev({ type: 'REASONING_MESSAGE_CONTENT', messageId: 2, delta: 'hmm', runId: 'trn_1' }),
        ev({ type: 'REASONING_END', messageId: 2, runId: 'trn_1' }),
      ],
      withUser(),
    );
    const r = s.messages[1].parts[0];
    expect(r.kind).toBe('thinking');
    if (r.kind !== 'thinking') return;
    expect(r.text).toBe('hmm');
    expect(r.endedAt! - r.startedAt).toBeGreaterThan(0);
    expect(r.durationMs).toBe(r.endedAt! - r.startedAt);
  });

  it('CHAT-QUEUE-4: a stopped run keeps its partial answer and ends as stopped', () => {
    const s = run(
      [
        ev({
          type: 'RUN_STARTED',
          threadId: 'cnv_1',
          runId: 'trn_1',
          input: { userMessageId: 1, kind: 'message' },
        }),
        ev({ type: 'TEXT_MESSAGE_START', messageId: 2, role: 'assistant', runId: 'trn_1' }),
        ev({ type: 'TEXT_MESSAGE_CONTENT', messageId: 2, delta: 'Partial', runId: 'trn_1' }),
        ev({
          type: 'RUN_FINISHED',
          threadId: 'cnv_1',
          runId: 'trn_1',
          outcome: 'success',
          result: { ending: 'stopped', assistantMessageId: 2 },
        }),
      ],
      withUser(),
    );
    expect(answerText(s.messages[1])).toBe('Partial');
    expect(s.messages[1].ending).toBe('stopped');
    expect(s.messages[1].streaming).toBe(false);
  });

  it('RUN_ERROR records the error on the answer and ends the run', () => {
    const s = run(
      [
        ev({
          type: 'RUN_STARTED',
          threadId: 'cnv_1',
          runId: 'trn_1',
          input: { userMessageId: 1, kind: 'message' },
        }),
        ev({
          type: 'RUN_ERROR',
          message: 'Cannot reach the model.',
          code: 'model_offline',
          partialKept: false,
          runId: 'trn_1',
        }),
      ],
      withUser(),
    );
    expect(s.messages[1].error?.code).toBe('model_offline');
    expect(s.run).toBeNull();
  });

  it('interrupts are kept for the confirm card', () => {
    const s = run(
      [
        ev({
          type: 'RUN_STARTED',
          threadId: 'cnv_1',
          runId: 'trn_1',
          input: { userMessageId: 1, kind: 'message' },
        }),
        ev({
          type: 'RUN_FINISHED',
          threadId: 'cnv_1',
          runId: 'trn_1',
          outcome: 'interrupt',
          interrupts: [
            {
              id: 'int_1',
              reason: 'confirm',
              toolCallId: 'call_1',
              expiresAt: T0 + 600_000,
              payload: {
                kind: 'generic',
                tool: 'create_alert',
                label: 'Create price alert',
                verb: 'Create alert',
                lines: [],
              },
            },
          ],
          result: { ending: 'awaiting_confirm', assistantMessageId: null },
        }),
      ],
      withUser(),
    );
    expect(s.interrupts[0].id).toBe('int_1');
    expect(s.messages[1].ending).toBe('awaiting_confirm');
  });

  it('CHAT-GENUI-2, CHAT-GENUI-1: widgets and suggested orders attach to their tool row; order status follows', () => {
    const start = run(
      [
        ev({
          type: 'RUN_STARTED',
          threadId: 'cnv_1',
          runId: 'trn_1',
          input: { userMessageId: 1, kind: 'message' },
        }),
      ],
      withUser(),
    );
    const s = run(
      [
        ev({
          type: 'TOOL_CALL_START',
          toolCallId: 'call_o',
          toolCallName: 'draft_order',
          parentMessageId: 2,
          runId: 'trn_1',
        }),
        ev({
          type: 'CUSTOM',
          name: 'stonks.widget',
          value: widget({ toolCallId: 'call_o' }),
          runId: 'trn_1',
        }),
        ev({ type: 'CUSTOM', name: 'stonks.suggested_order', value: order(), runId: 'trn_1' }),
        ev({
          type: 'CUSTOM',
          name: 'stonks.order_status',
          value: { draftId: 'drf_1', status: 'approved', at: T0 },
        }),
      ],
      start,
    );
    expect(s.tools['call_o'].widgets).toHaveLength(1);
    expect(s.tools['call_o'].orderIds).toEqual(['drf_1']);
    expect(s.orders['drf_1'].status).toBe('approved');
  });

  it('grounding, notices and outcome land on the right answer', () => {
    const base = run(answerScript('trn_1', 1, 2, ['AAPL closed at 189.5.']), withUser());
    const s = run(
      [
        ev({
          type: 'CUSTOM',
          name: 'stonks.grounding',
          value: {
            messageId: 2,
            state: 'checked',
            figures: [],
            claims: [],
            memoryClaims: [],
            asOf: null,
            stale: null,
            notChecked: [],
            mostlyUnverified: false,
          },
        }),
        ev({
          type: 'CUSTOM',
          name: 'stonks.notice',
          value: { kind: 'disclaimer', messageId: 2, data: {} },
        }),
        ev({
          type: 'CUSTOM',
          name: 'stonks.outcome',
          value: { runId: 'trn_1', changes: [], suggestedOrders: 0, ordersPlaced: 0 },
        }),
      ],
      base,
    );
    expect(s.messages[1].grounding?.state).toBe('checked');
    expect(s.messages[1].notices.map((n) => n.kind)).toEqual(['disclaimer']);
    expect(s.messages[1].outcome?.suggestedOrders).toBe(0);
  });

  it('CHAT-CONV-17: follow-up chips land on their answer, live and from the detail view', () => {
    const base = run(answerScript('trn_1', 1, 2, ['Growth is up.']), withUser());
    const items = [
      { kind: 'check' as const, text: 'Show the data behind this.' },
      { kind: 'topic' as const, text: 'Explain this in simpler words.' },
    ];
    const s = run(
      [ev({ type: 'CUSTOM', name: 'stonks.follow_ups', value: { messageId: 2, items } })],
      base,
    );
    expect(s.messages[1].followUps).toEqual(items);
    const stored = fromDetail({
      id: 'cnv_1',
      lastSeq: 3,
      messages: [
        { id: 1, role: 'user', content: 'Q', createdAt: '2026-12-05T10:00:00Z' },
        {
          id: 2,
          role: 'assistant',
          content: 'Growth is up.',
          createdAt: '2026-12-05T10:00:01Z',
          turnId: 'trn_1',
          meta: { ending: 'answered', followUps: items },
        },
      ],
      queue: { conversationId: 'cnv_1', items: [] },
    });
    expect(stored.messages[1].followUps).toEqual(items);
  });

  it('CHAT-QUEUE-11: the queue is the server snapshot', () => {
    const s = reduce(
      initialState('cnv_1'),
      ev({
        type: 'CUSTOM',
        name: 'stonks.queue',
        value: {
          conversationId: 'cnv_1',
          hold: null,
          items: [
            {
              id: 'q1',
              clientMessageId: 'c2',
              text: 'next',
              attachmentIds: [],
              contextRefs: [],
              state: 'queued',
              createdAt: T0,
            },
          ],
        },
      }),
    );
    expect(s.queue.items.map((q) => q.text)).toEqual(['next']);
  });

  it('a user message echo from another device lands after its parent', () => {
    const base = run(answerScript('trn_1', 1, 2, ['x']), withUser());
    const s = reduce(
      base,
      ev({
        type: 'CUSTOM',
        name: 'stonks.user_message',
        value: {
          messageId: 5,
          clientMessageId: 'other',
          parentId: 2,
          text: 'and MSFT?',
          attachmentIds: [],
          createdAt: T0,
        },
      }),
    );
    expect(s.messages.map((m) => m.id)).toEqual([1, 2, 5]);
  });

  it('stonks.reset asks for a refetch', () => {
    const s = reduce(
      initialState('cnv_1'),
      ev({ type: 'CUSTOM', name: 'stonks.reset', value: { reason: 'buffer_expired' } }),
    );
    expect(s.reset).toBe('buffer_expired');
  });

  it('CHAT-QUEUE-6: a run for an edited message drops the messages after it (the old branch)', () => {
    const base = run(answerScript('trn_1', 1, 2, ['first']), withUser());
    const edited = addLocalUser(base, {
      clientMessageId: 'cm-2',
      text: 'How is MSFT?',
      attachmentIds: [],
      contextRefs: [],
      at: T0,
      local: 'sending',
      parentId: null,
      replaceFromId: 1,
    });
    expect(edited.messages.map((m) => m.text)).toEqual(['How is MSFT?']);
  });

  it('CHAT-ATT-12: the detail view keeps each attachment kind, name and size on your message', () => {
    const s = fromDetail({
      id: 'cnv_1',
      lastSeq: 1,
      messages: [
        {
          id: 1,
          role: 'user',
          content: 'Q',
          createdAt: '2026-12-05T10:00:00Z',
          attachments: [
            { id: 'att_1', kind: 'image', name: 'chart.png', sizeBytes: 2048 },
            { id: 'att_2' },
          ],
        },
      ],
      queue: { conversationId: 'cnv_1', items: [] },
    });
    expect(s.messages[0].attachmentIds).toEqual(['att_1', 'att_2']);
    expect(s.messages[0].attachmentRefs).toEqual([
      { id: 'att_1', kind: 'image', name: 'chart.png', sizeBytes: 2048 },
      { id: 'att_2', kind: 'text', name: '', sizeBytes: 0 },
    ]);
  });

  it('builds state from the detail view, merging one turn into one answer', () => {
    const s = fromDetail({
      id: 'cnv_1',
      lastSeq: 42,
      messages: [
        {
          id: 1,
          role: 'user',
          content: 'Q',
          createdAt: '2026-12-05T10:00:00Z',
          clientMessageId: 'c1',
        },
        {
          id: 2,
          role: 'assistant',
          content: '',
          createdAt: '2026-12-05T10:00:01Z',
          turnId: 't1',
          toolCalls: [{ id: 'k1', name: 'get_prices', arguments: { t: 'A' } }],
        },
        {
          id: 3,
          role: 'tool',
          content: '{"x":1}',
          toolCallId: 'k1',
          createdAt: '2026-12-05T10:00:02Z',
        },
        {
          id: 4,
          role: 'assistant',
          content: 'Answer',
          createdAt: '2026-12-05T10:00:03Z',
          turnId: 't1',
          meta: { ending: 'answered' },
        },
      ],
      versions: [
        { messageId: 1, index: 2, count: 2, siblingIds: [9, 1], changedData: [false, false] },
      ],
      queue: { conversationId: 'cnv_1', items: [] },
    });
    expect(s.lastSeq).toBe(42);
    expect(s.messages.map((m) => m.role)).toEqual(['user', 'assistant']);
    expect(s.messages[1].parts.map((p) => p.kind)).toEqual(['tools', 'text']);
    expect(s.tools['k1'].result).toBe('{"x":1}');
    expect(s.versions[1].count).toBe(2);
    expect(s.messages[1].ending).toBe('answered');
  });

  it('CHAT-FAIL-20: an answer cut by a restart reloads as interrupted', () => {
    const detail = (meta?: Record<string, unknown>) =>
      fromDetail({
        id: 'c',
        messages: [
          { id: 1, role: 'user', content: 'Q', createdAt: '2026-12-05T10:00:00Z' },
          {
            id: 2,
            role: 'assistant',
            content: 'Half',
            status: 'interrupted',
            createdAt: '2026-12-05T10:00:01Z',
            turnId: 't1',
            ...(meta ? { meta } : {}),
          },
        ],
        queue: { conversationId: 'c', items: [] },
      });
    expect(detail().messages[1].ending).toBe('interrupted');
    expect(detail({ ending: 'interrupted' }).messages[1].ending).toBe('interrupted');
    expect(detail().messages[1].parts.map((p) => p.kind)).toEqual(['text']);
  });

  it('CHAT-STATE-5: an older page is prepended without duplicates', () => {
    const newer = fromDetail({
      id: 'c',
      messages: [{ id: 3, role: 'user', content: 'b', createdAt: '2026-12-05T10:00:00Z' }],
      queue: { conversationId: 'c', items: [] },
    });
    const older = fromDetail({
      id: 'c',
      messages: [
        { id: 1, role: 'user', content: 'a', createdAt: '2026-12-05T09:00:00Z' },
        { id: 3, role: 'user', content: 'b', createdAt: '2026-12-05T10:00:00Z' },
      ],
      queue: { conversationId: 'c', items: [] },
    });
    expect(prependPage(newer, older).messages.map((m) => m.id)).toEqual([1, 3]);
  });
});

describe('answer versions (CHAT-MSG-5)', () => {
  it('CHAT-MSG-5: a regenerated answer merged from several rows finds its versions by any row id', () => {
    const s = fromDetail({
      id: 'cnv_1',
      messages: [
        { id: 1, role: 'user', content: 'q', createdAt: '2026-12-05T10:00:00Z' },
        {
          id: 5,
          parentId: 1,
          role: 'assistant',
          content: '',
          turnId: 'trn_2',
          createdAt: '2026-12-05T10:00:01Z',
          toolCalls: [{ id: 'call_1', name: 'get_bars', arguments: {} }],
        },
        {
          id: 6,
          parentId: 5,
          role: 'assistant',
          content: 'second answer',
          turnId: 'trn_2',
          createdAt: '2026-12-05T10:00:02Z',
        },
      ],
      versions: [
        { messageId: 5, index: 2, count: 2, siblingIds: [2, 5], changedData: [false, false] },
      ],
      queue: { conversationId: 'cnv_1', items: [] },
    });
    const answer = s.messages[1];
    expect(answer.id).toBe(6);
    expect(versionOf(answer, s.versions)?.index).toBe(2);
    expect(versionOf(s.messages[0], s.versions)).toBeNull();
  });
});

describe('stampAnswerModel (CHAT-MODEL-10)', () => {
  it('names the model on a live answer and never overrides what the server sent', async () => {
    const { stampAnswerModel, reduce, initialState } = await import('./chat-state');
    let s = reduce(initialState('cnv_1'), {
      type: 'RUN_STARTED',
      runId: 'run_1',
      threadId: 'cnv_1',
      input: { kind: 'message', userMessageId: 1 },
    } as never);
    s = stampAnswerModel(s, 'run_1', { model: 'qwen', modelLabel: 'Qwen3.5 9B', thinking: true });
    const answer = s.messages.find((m) => m.role === 'assistant')!;
    expect(answer.info).toMatchObject({ modelLabel: 'Qwen3.5 9B', thinking: true });
    const again = stampAnswerModel(s, 'run_1', { model: 'gemma', modelLabel: 'Gemma 4 12B' });
    expect(again.messages.find((m) => m.role === 'assistant')!.info?.modelLabel).toBe('Qwen3.5 9B');
  });
});

describe('stampAnswerModel keeps the same state when there is nothing to do', () => {
  it('returns the input state for an answer already named', async () => {
    const { stampAnswerModel, reduce, initialState } = await import('./chat-state');
    let s = reduce(initialState('cnv_1'), {
      type: 'RUN_STARTED',
      runId: 'run_1',
      threadId: 'cnv_1',
      input: { kind: 'message', userMessageId: 1 },
    } as never);
    s = stampAnswerModel(s, 'run_1', { modelLabel: 'Qwen3.5 9B' });
    expect(stampAnswerModel(s, 'run_1', { modelLabel: 'Gemma 4 12B' })).toBe(s);
  });
});
