import type { AssistantStreamEvent } from '../../../api/assistant-events';
import {
  type ChatState,
  type ThinkingPart,
  addLocalUser,
  fromDetail,
  initialState,
  reduce,
} from './chat-state';
import { T0, ev, interleavedScript, resetSeq } from './testing';

// The live layer's reducer (spec 3.7 and 4.11.1). Events carry fields the
// backend lane adds; they are cast because assistant-events.ts may not list
// them yet.
const live = (e: Record<string, unknown>) => ev(e as never);

function withUser(): ChatState {
  const s = addLocalUser(initialState('cnv_1'), {
    clientMessageId: 'cm-1',
    text: 'Compare AAPL and MSFT',
    attachmentIds: [],
    contextRefs: [],
    at: T0,
    local: 'sending',
    parentId: null,
  });
  return reduce(
    s,
    // seq 0: the start state never hides the script's seq numbers from the reducer.
    ev({
      type: 'CUSTOM',
      seq: 0,
      name: 'stonks.user_message',
      value: {
        messageId: 1,
        clientMessageId: 'cm-1',
        parentId: null,
        text: 'Compare AAPL and MSFT',
        attachmentIds: [],
        createdAt: T0,
      },
    }),
  );
}

function run(events: AssistantStreamEvent[], start = withUser()): ChatState {
  return events.reduce(reduce, start);
}

describe('chat-state live layer', () => {
  beforeEach(() => resetSeq());

  it('CHAT-THINK: think 0, tool, think 1, text, in arrival order with segment durations', () => {
    const s = run(interleavedScript());
    const answer = s.messages[1];
    expect(answer.parts.map((p) => p.kind)).toEqual(['thinking', 'tools', 'thinking', 'text']);
    const [t0, , t1] = answer.parts as ThinkingPart[];
    expect(t0.segment).toBe(0);
    expect(t0.text).toBe('Need prices.');
    expect(t0.durationMs).toBe(1200);
    expect(t1.segment).toBe(1);
    expect(t1.durationMs).toBe(800);
    expect(t1.endedAt).not.toBeNull();
  });

  it('CHAT-TOOL: tool rows keep the server start, argsSummary, resultSummary and drop progress when done', () => {
    const events = interleavedScript();
    const mid = run(events.slice(0, 11));
    expect(mid.tools['c1'].startedAt).toBe(T0 + 50);
    expect(mid.tools['c1'].progress).toEqual({ message: 'Reading bars', pct: 40 });
    const s = run(events);
    const meta = s.tools['c1'].meta as { argsSummary?: string; resultSummary?: string };
    expect(meta.resultSummary).toBe('504 rows');
    expect(s.tools['c1'].progress).toBeNull();
  });

  it('CHAT-STREAM: the ending summary takes RUN_FINISHED usage and the step count', () => {
    const s = run(interleavedScript());
    expect(s.messages[1].summary).toEqual({
      elapsedMs: 63_000,
      steps: 2,
      completionTokens: 2100,
      tokensPerSecond: 38,
      changes: 0,
    });
    expect(s.usage).toBeNull();
    expect(s.watchedRunId).toBe('trn_1');
  });

  it('CHAT-STREAM-11: RUN_FINISHED toolSteps lands on the summary', () => {
    const events = interleavedScript();
    const last = events[events.length - 1] as unknown as { usage: Record<string, unknown> };
    last.usage = { ...last.usage, toolSteps: 12 };
    const s = run(events);
    expect(s.messages[1].summary?.toolSteps).toBe(12);
  });

  it('CHAT-STREAM: stonks.usage is kept while the run is set and dropped when it ends', () => {
    const events = interleavedScript();
    const s = run(events.slice(0, -1));
    expect(s.usage?.completionTokens).toBe(2100);
    expect(s.usage?.estimated).toBe(false);
  });

  it('CHAT-THINK: a server with no segment numbers still gets one part per reasoning run', () => {
    const runId = 'trn_1';
    const s = run([
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId,
        input: { userMessageId: 1, kind: 'message' },
      }),
      ev({ type: 'REASONING_START', messageId: 2, runId }),
      ev({ type: 'REASONING_MESSAGE_CONTENT', messageId: 2, runId, delta: 'a' }),
      ev({
        type: 'TOOL_CALL_START',
        toolCallId: 'c1',
        toolCallName: 'x',
        parentMessageId: 2,
        runId,
      }),
      ev({ type: 'REASONING_MESSAGE_CONTENT', messageId: 3, runId, delta: 'b' }),
      ev({ type: 'TEXT_MESSAGE_CONTENT', messageId: 3, runId, delta: 'Done' }),
    ]);
    const parts = s.messages[1].parts;
    expect(parts.map((p) => p.kind)).toEqual(['thinking', 'tools', 'thinking', 'text']);
    expect((parts[0] as ThinkingPart).endedAt).not.toBeNull();
    expect((parts[2] as ThinkingPart).segment).toBe(1);
    expect((parts[2] as ThinkingPart).endedAt).not.toBeNull();
  });

  it('CHAT-THINK: a stop while thinking marks the open segment stopped', () => {
    const runId = 'trn_1';
    const s = run([
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId,
        input: { userMessageId: 1, kind: 'message' },
      }),
      ev({ type: 'REASONING_MESSAGE_CONTENT', messageId: 2, runId, delta: 'hmm' }),
      live({
        type: 'CUSTOM',
        name: 'stonks.stop_ack',
        runId,
        value: { runId, writeRunning: false },
      }),
      ev({
        type: 'RUN_FINISHED',
        threadId: 'cnv_1',
        runId,
        outcome: 'success',
        result: { ending: 'stopped', assistantMessageId: 2 },
      }),
    ]);
    const p = s.messages[1].parts[0] as ThinkingPart;
    expect(p.stopped).toBe(true);
    expect(s.messages[1].summary).toBeNull();
  });

  it('CHAT-STREAM: stop_ack shows Stopping, or Finishing a change while a write runs', () => {
    const runId = 'trn_1';
    const start = run([
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId,
        input: { userMessageId: 1, kind: 'message' },
      }),
    ]);
    const a = reduce(
      start,
      live({
        type: 'CUSTOM',
        name: 'stonks.stop_ack',
        runId,
        value: { runId, writeRunning: false },
      }),
    );
    expect(a.status?.phase).toBe('stopping');
    const b = reduce(
      start,
      live({
        type: 'CUSTOM',
        name: 'stonks.stop_ack',
        runId,
        value: { runId, writeRunning: true },
      }),
    );
    expect(b.status?.phase).toBe('finishing_write');
  });

  it('plan snapshots replace each other and a new turn clears the old plan', () => {
    const runId = 'trn_1';
    const items = [
      { id: 'a', text: 'Read prices', status: 'done' },
      { id: 'b', text: 'Compare', status: 'active' },
    ];
    const s = run([
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId,
        input: { userMessageId: 1, kind: 'message' },
      }),
      live({ type: 'CUSTOM', name: 'stonks.plan', runId, value: { runId, items } }),
    ]);
    expect(s.plan?.items.map((i) => i.status)).toEqual(['done', 'active']);
    const next = reduce(
      s,
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId: 'trn_2',
        input: { userMessageId: 1, kind: 'message' },
      }),
    );
    expect(next.plan).toBeNull();
  });

  it('unknown custom events change nothing', () => {
    const s = withUser();
    const after = reduce(s, live({ type: 'CUSTOM', name: 'stonks.future_thing', value: {} }));
    expect(after.messages).toBe(s.messages);
  });

  it('CHAT-THINK: stored segments come back among the parts at their positions', () => {
    const s = fromDetail({
      id: 'cnv_1',
      lastSeq: 9,
      queue: { conversationId: 'cnv_1', items: [] },
      messages: [
        { id: 1, role: 'user', content: 'Hi', createdAt: '2026-12-05T10:00:00Z' },
        {
          id: 2,
          role: 'assistant',
          content: 'Answer',
          turnId: 'trn_1',
          createdAt: '2026-12-05T10:00:05Z',
          toolCalls: [{ id: 'c1', name: 'get_prices', arguments: {} }],
          meta: {
            reasoningSegments: [
              { segment: 0, text: 'first', durationMs: 900, afterPartIndex: -1 },
              { segment: 1, text: 'second', durationMs: 400, afterPartIndex: 0 },
            ],
          },
        },
      ],
    });
    const parts = s.messages[1].parts;
    expect(parts.map((p) => p.kind)).toEqual(['thinking', 'tools', 'thinking', 'text']);
    expect((parts[2] as ThinkingPart).text).toBe('second');
    expect((parts[2] as ThinkingPart).durationMs).toBe(400);
  });

  it('CHAT-THINK: an older stored reasoning text reads first in its row', () => {
    const s = fromDetail({
      id: 'cnv_1',
      queue: { conversationId: 'cnv_1', items: [] },
      messages: [
        { id: 1, role: 'user', content: 'Hi', createdAt: '2026-12-05T10:00:00Z' },
        {
          id: 2,
          role: 'assistant',
          content: 'Answer',
          reasoning: 'why',
          reasoningMs: 2000,
          createdAt: '2026-12-05T10:00:05Z',
        },
      ],
    });
    const parts = s.messages[1].parts;
    expect(parts.map((p) => p.kind)).toEqual(['thinking', 'text']);
    expect((parts[0] as ThinkingPart).durationMs).toBe(2000);
  });

  describe('REQ-OPS-CD-53: a turn paused for an update', () => {
    const start = (runId: string, parentRunId?: string) =>
      ev({
        type: 'RUN_STARTED',
        threadId: 'cnv_1',
        runId,
        input: { userMessageId: 1, kind: parentRunId ? 'resume' : 'message', parentRunId },
      });
    const pause = (runId: string) => [
      ev({
        type: 'CUSTOM',
        name: 'stonks.paused',
        runId,
        value: { runId, resumeAfter: 'update', text: 'Paused' },
      }),
      ev({
        type: 'RUN_FINISHED',
        threadId: 'cnv_1',
        runId,
        outcome: 'success',
        result: { ending: 'paused_update', assistantMessageId: 2 },
      }),
    ];

    it('says so, then the second half takes the place of an empty answer', () => {
      const paused = run([start('trn_1'), ...pause('trn_1')]);
      expect(paused.run).toBeNull();
      expect(paused.messages.at(-1)?.ending).toBe('paused_update');
      const on = reduce(paused, start('trn_2', 'trn_1'));
      expect(on.messages.map((m) => m.runId ?? m.role)).toEqual(['user', 'trn_2']);
    });

    it('keeps what the first half did and drops only the line', () => {
      const tool = () =>
        ev({
          type: 'TOOL_CALL_START',
          toolCallId: 'c1',
          toolCallName: 'get_portfolio',
          parentMessageId: 2,
          runId: 'trn_1',
        });
      const on = run([start('trn_1'), tool(), ...pause('trn_1'), start('trn_2', 'trn_1')]);
      const first = on.messages.find((m) => m.runId === 'trn_1');
      expect(first?.parts.map((p) => p.kind)).toEqual(['tools']);
      expect(first?.ending).toBeNull();
      expect(on.run?.runId).toBe('trn_2');
    });
  });
});
