import { TestBed } from '@angular/core/testing';

import { AssistantService } from '../../../api/assistant.service';
import { activeFormat, browserFormat } from '../../../core/format/format';
import { StatusStore } from './status-store';
import { status } from './testing';

async function flush(): Promise<void> {
  for (let i = 0; i < 5; i++) await Promise.resolve();
}

describe('StatusStore', () => {
  let shellStatus: ReturnType<typeof vi.fn>;
  let store: StatusStore;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse('2026-12-06T11:00:00Z'));
    shellStatus = vi.fn(async () => status());
    TestBed.configureTestingModule({
      providers: [StatusStore, { provide: AssistantService, useValue: { shellStatus } }],
    });
    store = TestBed.inject(StatusStore);
  });

  afterEach(() => {
    store.stop();
    vi.useRealTimers();
  });

  it('CHAT-FAIL-2: rechecks every 15 s', async () => {
    store.start();
    await flush();
    expect(shellStatus).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(shellStatus).toHaveBeenCalledTimes(2);
  });

  it('CHAT-STREAM-6: a model load on the server is passed to the chat with its start', async () => {
    shellStatus.mockResolvedValue(status({ loading: true, loadingSince: '2026-12-06T10:59:30Z' }));
    store.start();
    await flush();
    expect(store.modelLoadingSince()).toBe(Date.parse('2026-12-06T10:59:30Z'));
    shellStatus.mockResolvedValue(status());
    await vi.advanceTimersByTimeAsync(15_000);
    expect(store.modelLoadingSince()).toBeNull();
  });

  it('CHAT-STREAM-6: the usual load time from the status check reaches the chat', async () => {
    shellStatus.mockResolvedValue(status({ loadEstimateSeconds: 14 }));
    store.start();
    await flush();
    expect(store.modelLoadEstimateS()).toBe(14);
    shellStatus.mockResolvedValue(status());
    await vi.advanceTimersByTimeAsync(15_000);
    expect(store.modelLoadEstimateS()).toBeNull();
  });

  it('CHAT-FAIL-2: with the model offline, Send is blocked with a countdown to the next check', async () => {
    shellStatus.mockResolvedValue(status({ reachable: false }));
    store.start();
    await flush();
    const block = store.sendBlock();
    expect(block?.reason).toBe('model_offline');
    expect(block?.until).toBe(Date.now() + 15_000);
    expect(store.offlineText()).toBe('The model is offline. Trying again in 15 s.');
    await vi.advanceTimersByTimeAsync(5_000);
    expect(store.offlineText()).toBe('The model is offline. Trying again in 10 s.');
  });

  it('CHAT-FAIL-2: Send opens again as soon as a check succeeds', async () => {
    shellStatus.mockResolvedValueOnce(status({ reachable: false }));
    store.start();
    await flush();
    expect(store.sendBlock()?.reason).toBe('model_offline');
    await vi.advanceTimersByTimeAsync(15_000);
    expect(store.sendBlock()).toBe(null);
  });

  it('CHAT-FAIL-2: a failed status call counts as offline and backs off to 30 then 60 s', async () => {
    shellStatus.mockRejectedValue(new Error('down'));
    store.start();
    await flush();
    expect(store.sendBlock()?.reason).toBe('model_offline');
    await vi.advanceTimersByTimeAsync(15_000);
    expect(shellStatus).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(shellStatus).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(shellStatus).toHaveBeenCalledTimes(3);
  });

  it('never stalls: a status call that hangs is given up after 10 s', async () => {
    shellStatus.mockImplementationOnce(() => new Promise(() => undefined));
    store.start();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(store.sendBlock()?.reason).toBe('model_offline');
  });

  it('CHAT-SAFE-6: a frozen envelope blocks with its end time and reason', async () => {
    shellStatus.mockResolvedValue(
      status({
        envelope: {
          ...status().envelope,
          mode: 'frozen',
          frozenUntil: '2026-12-06T15:00:00Z',
          reason: 'Too many changes',
        },
      }),
    );
    store.start();
    await flush();
    expect(store.sendBlock()).toEqual({
      reason: 'frozen',
      until: Date.parse('2026-12-06T15:00:00Z'),
      text: 'Too many changes',
    });
  });

  it('CHAT-SAFE-20: no daily or rate cap ever blocks sending', async () => {
    shellStatus.mockResolvedValue(status());
    store.start();
    await flush();
    expect(store.sendBlock()).toBe(null);
  });

  it('CHAT-STATE-1: not configured blocks as not_configured', async () => {
    shellStatus.mockResolvedValue(status({ configured: false }));
    store.start();
    await flush();
    expect(store.sendBlock()?.reason).toBe('not_configured');
  });

  it('CHAT-PRIV-1: a remote model not yet accepted blocks Send', async () => {
    shellStatus.mockResolvedValue(status({ remoteModel: 'gpu.example' }));
    store.start();
    await flush();
    expect(store.sendBlock()?.reason).toBe('remote_model');
  });

  it('CHAT-SAFE-8: a viewer or a research-only envelope reads as research only', async () => {
    shellStatus.mockResolvedValue(status({ role: 'viewer' }));
    store.start();
    await flush();
    expect(store.envelopeResearchOnly()).toBe(true);
  });

  it('exposes vision, thinking and steps for the chat view', async () => {
    shellStatus.mockResolvedValue(
      status({ capabilities: { tools: true, vision: false, thinking: false }, maxSteps: 5 }),
    );
    store.start();
    await flush();
    expect(store.visionAvailable()).toBe(false);
    expect(store.thinkingAvailable()).toBe(false);
    expect(store.maxSteps()).toBe(5);
  });

  it('CHAT-SAFE-6: checks again at once when the tab becomes visible', async () => {
    store.start();
    await flush();
    document.dispatchEvent(new Event('visibilitychange'));
    await flush();
    expect(shellStatus).toHaveBeenCalledTimes(2);
  });

  it('keeps chat times in the zone of the person (REQ-ACCT-ID-9)', () => {
    store.prefs.update((p) => ({ ...p, singleKeyShortcuts: false }));
    activeFormat.set({ locale: 'en-GB', timeZone: 'Asia/Tokyo', dateStyle: 'iso' });
    expect(store.prefs()).toMatchObject({ timeZone: 'Asia/Tokyo', singleKeyShortcuts: false });
    activeFormat.set(browserFormat());
  });
});
