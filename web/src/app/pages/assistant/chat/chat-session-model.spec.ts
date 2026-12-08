import { TestBed } from '@angular/core/testing';

import { AssistantChatService } from '../../../api/assistant-chat.service';
import { ASSISTANT_STREAM } from '../../../api/assistant-stream';
import { ANNOUNCER, ATTACHMENTS_PORT, MODEL_PORT, SESSION_PORT } from '../contracts';
import { CHAT_FRAME_SCHEDULER, ChatSession } from './chat-session';
import { localLine } from './user-message';
import {
  FakeStream,
  T0,
  aSwitch,
  answerScript,
  fakeAttachments,
  fakeModels,
  resetSeq,
} from './testing';

function detail(partial: Record<string, unknown> = {}) {
  return {
    id: 'cnv_1',
    title: 'Chat',
    createdAt: '2026-12-05T10:00:00Z',
    updatedAt: '2026-12-05T10:00:00Z',
    lastSeq: 0,
    messages: [],
    queue: { conversationId: 'cnv_1', items: [] },
    ...partial,
  };
}

describe('ChatSession: the chat model', () => {
  let api: Record<string, ReturnType<typeof vi.fn>>;
  let models: ReturnType<typeof fakeModels>;
  let attachments: ReturnType<typeof fakeAttachments>;
  let session: ChatSession;

  beforeEach(async () => {
    resetSeq();
    api = {
      detail: vi.fn(async () => detail({ model: 'qwen' })),
      send: vi.fn(async (_id: string, body: { clientMessageId: string }) => ({
        message: {
          id: 1,
          role: 'user',
          content: 'x',
          createdAt: '2026-12-05T10:00:00Z',
          clientMessageId: body.clientMessageId,
        },
        turn: { id: 'trn_1', kind: 'message', status: 'running' },
      })),
      create: vi.fn(async () => ({ id: 'cnv_new' })),
      stop: vi.fn(async () => undefined),
      updateSettings: vi.fn(async () => ({})),
    };
    models = fakeModels();
    attachments = fakeAttachments();
    TestBed.configureTestingModule({
      providers: [
        ChatSession,
        { provide: AssistantChatService, useValue: api },
        { provide: ASSISTANT_STREAM, useValue: new FakeStream() },
        { provide: SESSION_PORT, useValue: { reauthenticate: vi.fn(async () => true) } },
        { provide: ATTACHMENTS_PORT, useValue: attachments },
        { provide: MODEL_PORT, useValue: models },
        { provide: CHAT_FRAME_SCHEDULER, useValue: (cb: () => void) => (cb(), () => undefined) },
      ],
    });
    vi.spyOn(TestBed.inject(ANNOUNCER), 'announce').mockImplementation(() => undefined);
    session = TestBed.inject(ChatSession);
    await session.open('cnv_1', 'cnv_1');
  });

  afterEach(() => session.dispose());

  it('CHAT-MODEL-10: an answer sent from this page names its model, though the run starts before RUN_STARTED', async () => {
    // The send starts the run at once (CHAT-STREAM-4); the answer it then
    // streams must still carry the model label (e2e pick during an answer).
    const stream = TestBed.inject(ASSISTANT_STREAM) as unknown as FakeStream;
    await session.send({ text: 'hello', attachmentIds: [], contextRefs: [] });
    TestBed.tick();
    const script = answerScript('trn_1', 1, 2, ['Hi.']);
    // RUN_STARTED arrives on its own, as a long answer streams over seconds
    stream.emit(script[0]);
    session.flush();
    TestBed.tick();
    stream.emit(...script.slice(1));
    session.flush();
    TestBed.tick();
    const answer = session.messages().find((m) => m.role === 'assistant')!;
    expect(answer.info?.modelLabel).toBe('Qwen3.5 9B');
  });

  it('CHAT-MODEL-10: a pick made before RUN_STARTED does not rename the answer already running', async () => {
    // e2e test_pick_during_a_streaming_answer: the run starts at send, the
    // person picks another model, then RUN_STARTED adds the answer.
    const stream = TestBed.inject(ASSISTANT_STREAM) as unknown as FakeStream;
    await session.send({ text: 'hello', attachmentIds: [], contextRefs: [] });
    TestBed.tick();
    await session.setModel('gemma');
    TestBed.tick();
    const script = answerScript('trn_1', 1, 2, ['Hi.']);
    stream.emit(script[0]);
    session.flush();
    TestBed.tick();
    stream.emit(...script.slice(1));
    session.flush();
    TestBed.tick();
    const answer = session.messages().find((m) => m.role === 'assistant')!;
    expect(answer.info?.modelLabel).toBe('Qwen3.5 9B');
  });

  it('CHAT-MODEL-9: the chat answers on its picked model, the default when none', () => {
    expect(session.modelId()).toBe('qwen');
    models.lockToDefault.set(true);
    expect(session.modelId()).toBe('gemma');
  });

  it('CHAT-MODEL-9: a pick with no answer running is saved on the chat and starts the switch', async () => {
    await session.setModel('gemma');
    expect(api['updateSettings']).toHaveBeenCalledWith('cnv_1', { clearModel: true });
    expect(models.pick).toHaveBeenCalledWith('gemma');
    await session.setModel('qwen');
    expect(api['updateSettings']).toHaveBeenLastCalledWith('cnv_1', { model: 'qwen' });
  });

  it('CHAT-MODEL-8: a message sent during the switch is held as "Sends when X is ready", then sent', async () => {
    models.current.set(aSwitch({ status: 'loading' }));
    await session.send({ text: 'hello', attachmentIds: [], contextRefs: [] });
    expect(api['send']).not.toHaveBeenCalled();
    const held = session.messages().at(-1)!;
    expect(held.local).toBe('held_model');
    expect(localLine(held)).toBe('Sends when Qwen3.5 9B is ready');
    models.current.set(aSwitch({ status: 'ready', finishedAt: T0 }));
    TestBed.tick();
    await vi.waitFor(() => expect(api['send']).toHaveBeenCalledTimes(1));
  });

  it('CHAT-MODEL-8: if the switch fails the message goes back into the composer with its attachments', async () => {
    models.current.set(aSwitch({ status: 'loading' }));
    await session.send({ text: 'hello', attachmentIds: ['att_1'], contextRefs: [] });
    models.current.set(aSwitch({ status: 'failed', errorCode: 'low_memory', error: 'x' }));
    TestBed.tick();
    expect(api['send']).not.toHaveBeenCalled();
    expect(session.returned()).toEqual({ text: 'hello', attachmentIds: ['att_1'] });
    expect(session.messages().some((m) => m.local === 'held_model')).toBe(false);
  });
});

describe('ChatSession: a failed pick', () => {
  it('goes back to the loaded model, so the picker shows what answers next', async () => {
    const models = fakeModels();
    const api = {
      detail: vi.fn(async () => detail({ model: 'qwen' })),
      updateSettings: vi.fn(async () => ({})),
    };
    TestBed.configureTestingModule({
      providers: [
        ChatSession,
        { provide: AssistantChatService, useValue: api },
        { provide: ASSISTANT_STREAM, useValue: new FakeStream() },
        { provide: SESSION_PORT, useValue: { reauthenticate: vi.fn(async () => true) } },
        { provide: ATTACHMENTS_PORT, useValue: fakeAttachments() },
        { provide: MODEL_PORT, useValue: models },
        { provide: CHAT_FRAME_SCHEDULER, useValue: (cb: () => void) => (cb(), () => undefined) },
      ],
    });
    const session = TestBed.inject(ChatSession);
    await session.open('cnv_1', 'cnv_1');
    models.current.set(aSwitch({ status: 'failed', errorCode: 'low_memory', error: 'x' }));
    TestBed.tick();
    expect(session.modelId()).toBe('gemma');
    expect(api.updateSettings).toHaveBeenCalledWith('cnv_1', { clearModel: true });
    session.dispose();
  });
});
