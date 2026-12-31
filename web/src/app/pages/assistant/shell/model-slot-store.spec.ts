import { TestBed } from '@angular/core/testing';

import {
  ASSISTANT_MODEL_EVENTS,
  AssistantModelsService,
  type ModelStreamEvent,
} from '../../../api/assistant-models.service';
import type { ModelSlotView, SwitchView } from '../../../api/generated/types.gen';
import { ApiError } from '../../../core/http/api-error';
import { ModelSlotStore, SEEN_KEY, awayLineFor, toSwitch } from './model-slot-store';

function slotView(over: Partial<ModelSlotView> = {}): ModelSlotView {
  return {
    managed: true,
    loaded: 'gemma',
    loaded_label: 'Gemma 4 12B',
    placement: 'gpu',
    switching: null,
    queue_length: 0,
    running_turns: 0,
    others_using: false,
    busy: false,
    busy_message: null,
    paused_until: null,
    lock_to_default: false,
    thinking_allowed: true,
    default_model: 'gemma',
    models: [
      {
        id: 'gemma',
        label: 'Gemma 4 12B',
        model: 'gemma4:12b-it-q4_K_M',
        hint: 'Quickest to answer and best at reading charts',
        state: 'loaded',
        state_text: 'Loaded',
        estimate_seconds: 9,
        last_load_seconds: 9,
        failed_until: null,
        supports_thinking: true,
        supports_vision: true,
        research: true,
        thinking_first_answer_seconds: null,
      },
      {
        id: 'qwen',
        label: 'Qwen3.5 9B',
        model: 'qwen3.5:9b-q4_K_M',
        hint: 'Lighter on the GPU and writes faster once it starts',
        state: 'loadable',
        state_text: 'About 9 s to load',
        estimate_seconds: 9,
        last_load_seconds: 8,
        failed_until: null,
        supports_thinking: true,
        supports_vision: true,
        research: false,
        thinking_first_answer_seconds: 25,
      },
    ],
    health: [],
    ...over,
  } as ModelSlotView;
}

function switchView(over: Partial<SwitchView> = {}): SwitchView {
  return {
    id: 'msw_1',
    reason: 'pick',
    mine: true,
    from_model: 'gemma',
    from_label: 'Gemma 4 12B',
    to_model: 'qwen',
    to_label: 'Qwen3.5 9B',
    status: 'loading',
    phases: { waiting: '2026-12-07T10:00:00Z', loading: '2026-12-07T10:00:02Z' },
    phase_started_at: '2026-12-07T10:00:02Z',
    created_at: '2026-12-07T10:00:00Z',
    finished_at: null,
    elapsed_seconds: 2,
    load_elapsed_seconds: 0,
    load_seconds: null,
    estimate_seconds: 9,
    first_loads: false,
    slow: false,
    queue_position: null,
    wait_seconds: null,
    waiting_for_other_chat: false,
    placement: null,
    error_code: null,
    error: null,
    notice: null,
    retry_at: null,
    ...over,
  } as SwitchView;
}

class FakeEvents {
  handlers: { event(e: ModelStreamEvent): void; ended(): void } | null = null;
  opened = 0;
  open(h: { event(e: ModelStreamEvent): void; ended(): void }) {
    this.handlers = h;
    this.opened += 1;
    return { close: () => (this.handlers = null) };
  }
}

describe('ModelSlotStore', () => {
  function setup(api: Partial<Record<keyof AssistantModelsService, unknown>> = {}) {
    localStorage.clear();
    const events = new FakeEvents();
    const service = {
      slot: vi.fn(async () => slotView()),
      switchTo: vi.fn(async () => switchView({ status: 'waiting' })),
      cancel: vi.fn(async () => switchView({ status: 'cancelled' })),
      retry: vi.fn(async () => switchView({ id: 'msw_2', status: 'waiting' })),
      since: vi.fn(async () => [] as SwitchView[]),
      warm: vi.fn(async () => null),
      ...api,
    };
    TestBed.configureTestingModule({
      providers: [
        ModelSlotStore,
        { provide: AssistantModelsService, useValue: service },
        { provide: ASSISTANT_MODEL_EVENTS, useValue: events },
      ],
    });
    return { store: TestBed.inject(ModelSlotStore), events, service };
  }

  it('toSwitch reads the loading start from the phases (CHAT-MODEL-2)', () => {
    const sw = toSwitch(switchView());
    expect(sw.loadStartedAt).toBe(Date.parse('2026-12-07T10:00:02Z'));
    expect(sw.toLabel).toBe('Qwen3.5 9B');
  });

  it('CHAT-MODEL-2, -31: start reads the slot, lists the models with hints, and follows every phase', async () => {
    const { store, events } = setup();
    await store.start();
    expect(store.models().map((m) => [m.label, m.hint])).toEqual([
      ['Gemma 4 12B', 'Quickest to answer and best at reading charts'],
      ['Qwen3.5 9B', 'Lighter on the GPU and writes faster once it starts'],
    ]);
    expect(store.defaultId()).toBe('gemma');
    events.handlers!.event({ kind: 'switch', switch: switchView({ status: 'unloading' }) });
    expect(store.current()?.status).toBe('unloading');
    events.handlers!.event({ kind: 'switch', switch: switchView({ status: 'loading' }) });
    expect(store.current()?.status).toBe('loading');
  });

  it('CHAT-MODEL-23: a dropped stream reconnects and reads the state again, never a second switch', async () => {
    vi.useFakeTimers();
    const { store, events, service } = setup();
    await store.start();
    events.handlers!.ended();
    await vi.advanceTimersByTimeAsync(1_100);
    expect(events.opened).toBe(2);
    expect(service.slot).toHaveBeenCalledTimes(2);
    expect(service.switchTo).not.toHaveBeenCalled();
    vi.useRealTimers();
  });

  it('pick starts a switch only for another model', async () => {
    const { store, service } = setup();
    await store.start();
    expect(await store.pick('gemma')).toBeNull();
    const sw = await store.pick('qwen');
    expect(service.switchTo).toHaveBeenCalledWith('qwen');
    expect(sw?.status).toBe('waiting');
  });

  it('a refused pick shows as your failed switch with the server sentence (CHAT-MODEL-38)', async () => {
    const { store } = setup({
      switchTo: vi.fn(async () => {
        throw new ApiError(
          409,
          'Conflict',
          'Your admin set Gemma 4 12B for all chats',
          [],
          'locked',
        );
      }),
    });
    await store.start();
    const sw = await store.pick('qwen');
    expect(sw).toMatchObject({ status: 'failed', mine: true });
    expect(store.current()?.error).toBe('Your admin set Gemma 4 12B for all chats');
  });

  it('CHAT-MODEL-24: a switch that ended while you were away gives one line', async () => {
    const { store } = setup({
      since: vi.fn(async () => [
        switchView({ status: 'ready', finished_at: '2026-12-07T10:00:09Z' }),
      ]),
    });
    localStorage.setItem(SEEN_KEY, '2026-12-07T09:00:00Z');
    await store.start();
    await Promise.resolve();
    await Promise.resolve();
    expect(store.awayLine()).toBe('Switched to Qwen3.5 9B while you were away');
  });

  it('CHAT-MODEL-24: the away line for a failure gives the reason', () => {
    expect(
      awayLineFor([
        toSwitch(switchView({ status: 'failed', error_code: 'low_memory', error: 'x' })),
      ]),
    ).toBe('The switch to Qwen3.5 9B failed: not enough free memory');
  });

  it('an ended switch can be dismissed; a running one cannot', async () => {
    const { store, events } = setup();
    await store.start();
    events.handlers!.event({ kind: 'switch', switch: switchView({ status: 'loading' }) });
    store.dismiss('msw_1');
    expect(store.current()).not.toBeNull();
    events.handlers!.event({
      kind: 'switch',
      switch: switchView({ status: 'failed', error_code: 'stuck', error: 'x' }),
    });
    expect(store.current()).toBeNull();
  });

  it('CHAT-MODEL-27: warming goes through the slot only for a model that is not loaded', async () => {
    const { store, service } = setup();
    await store.start();
    store.warm('gemma');
    store.warm('qwen');
    expect(service.warm).toHaveBeenCalledTimes(1);
    expect(service.warm).toHaveBeenCalledWith('qwen');
  });

  describe('a switch that ended while its event stream was down', () => {
    async function dropDuringLoading(api: Partial<Record<string, unknown>>) {
      vi.useFakeTimers();
      const made = setup(api);
      await made.store.start();
      made.events.handlers!.event({ kind: 'switch', switch: switchView({ status: 'loading' }) });
      made.events.handlers!.ended();
      return made;
    }
    afterEach(() => vi.useRealTimers());

    it('CHAT-MODEL-23: reads how it ended, so the chat stops waiting', async () => {
      const { store } = await dropDuringLoading({
        since: vi.fn(async () => [
          switchView({
            status: 'failed',
            error_code: 'low_memory',
            error: 'Not enough free memory',
            finished_at: '2026-12-07T10:00:09Z',
          }),
        ]),
      });
      await vi.advanceTimersByTimeAsync(1_100);
      expect(store.current()).toMatchObject({ id: 'msw_1', status: 'failed' });
      expect(store.current()?.error).toBe('Not enough free memory');
    });

    it('CHAT-MODEL-23: a switch the server cannot tell about is ready once its model is loaded', async () => {
      const slot = vi.fn(async () => slotView());
      const { store } = await dropDuringLoading({
        slot,
        since: vi.fn(async () => {
          throw new ApiError(503, 'Unavailable', 'busy', [], null);
        }),
      });
      slot.mockResolvedValue(slotView({ loaded: 'qwen', loaded_label: 'Qwen3.5 9B' }));
      await vi.advanceTimersByTimeAsync(1_100);
      expect(store.current()?.status).toBe('ready');
    });

    it('CHAT-MODEL-23: and has failed when another model is loaded', async () => {
      const { store } = await dropDuringLoading({});
      await vi.advanceTimersByTimeAsync(1_100);
      expect(store.current()?.status).toBe('failed');
      expect(store.current()?.finishedAt).not.toBeNull();
    });

    it('a slot read from before a pick never ends that pick', async () => {
      const { store } = setup({
        since: vi.fn(async () => [switchView({ status: 'waiting' })]),
      });
      await store.start();
      await store.pick('qwen');
      await store.refresh();
      expect(store.current()?.status).toBe('waiting');
    });
  });
});
