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
});
