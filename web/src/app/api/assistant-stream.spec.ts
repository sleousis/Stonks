import { FetchAssistantStream } from './assistant-stream';

function capture() {
  const calls: { url: string; headers: Record<string, string> }[] = [];
  const fetchImpl = vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, headers: { ...(init?.headers as Record<string, string>) } });
    return new Response('', { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
  }) as unknown as typeof fetch;
  return { calls, stream: new FetchAssistantStream(fetchImpl, () => null) };
}

const handlers = () => ({ event: vi.fn(), ended: vi.fn(), open: vi.fn() });

describe('FetchAssistantStream', () => {
  it('CHAT-FAIL-4: a stream opened at seq 0 asks for every event from the start', async () => {
    // A new chat opens its stream while the first send is in flight. Without
    // a position the server sends only events after it subscribed, and a fast
    // turn that ran first was lost: no answer, no status, no Stop.
    const { calls, stream } = capture();
    stream.open('cnv_1', 0, handlers());
    await Promise.resolve();
    expect(calls[0].headers['Last-Event-ID']).toBe('0');
  });

  it('CHAT-FAIL-4: a reattach resumes after the last seen seq', async () => {
    const { calls, stream } = capture();
    stream.open('cnv_1', 17, handlers());
    await Promise.resolve();
    expect(calls[0].headers['Last-Event-ID']).toBe('17');
  });

  it('CHAT-STREAM-4: the stream bypasses the service worker, which would hold it unopened', async () => {
    // Incident 2026-12-08 21:03: a new chat's first answer never showed. The
    // ngsw "assistant-chats" data group matches /api/assistant/conversations/**,
    // events included, and its freshness strategy awaits cache.put on a clone
    // of the response. A stream never ends, so the page never got the response.
    const { calls, stream } = capture();
    stream.open('cnv_1', 0, handlers());
    await Promise.resolve();
    expect(calls[0].headers['ngsw-bypass']).toBe('true');
  });

  it('CHAT-STREAM: a clean server close reports closed, not a network failure', async () => {
    const body = [
      'id: 3',
      'data: {"type":"STEP_STARTED","seq":3,"timestamp":1,"stepName":"x"}',
      '',
      '',
    ].join('\n');
    const fetchImpl = vi.fn(
      async () =>
        new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }),
    ) as unknown as typeof fetch;
    const h = { event: vi.fn(), ended: vi.fn(), open: vi.fn(), frame: vi.fn() };
    new FetchAssistantStream(fetchImpl, () => null).open('cnv_1', 0, h);
    await vi.waitFor(() => expect(h.ended).toHaveBeenCalled());
    expect(h.ended).toHaveBeenCalledWith('closed');
    expect(h.event).toHaveBeenCalledTimes(1);
    expect(h.frame).toHaveBeenCalled();
  });

  it('CHAT-STREAM: a failed read reports network', async () => {
    const broken = new ReadableStream<Uint8Array>({
      pull(controller) {
        controller.error(new Error('reset'));
      },
    });
    const fetchImpl = vi.fn(
      async () => new Response(broken, { status: 200 }),
    ) as unknown as typeof fetch;
    const h = { event: vi.fn(), ended: vi.fn(), open: vi.fn() };
    new FetchAssistantStream(fetchImpl, () => null).open('cnv_1', 0, h);
    await vi.waitFor(() => expect(h.ended).toHaveBeenCalled());
    expect(h.ended).toHaveBeenCalledWith('network');
  });
});
