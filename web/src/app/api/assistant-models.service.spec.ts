import { fakeBrowser, pushBody } from '../../testing/browser-tabs';
import { tick } from '../../testing/http';
import { STREAM_SILENCE_MS } from '../core/live/event-stream';
import { FetchModelEvents, type ModelStreamEvent } from './assistant-models.service';

describe('FetchModelEvents', () => {
  /** A server that opens a new stream for every read. */
  function server() {
    const streams: ReturnType<typeof pushBody>[] = [];
    const fetchFn = vi.fn(async () => {
      const stream = pushBody();
      streams.push(stream);
      return { ok: true, status: 200, body: stream.body } as unknown as Response;
    });
    return { streams, fetchFn: fetchFn as unknown as typeof fetch, reads: fetchFn };
  }

  function tab(fetchFn: typeof fetch, browser: ReturnType<typeof fakeBrowser>, person = 'usr_1') {
    const seen: string[] = [];
    const ended = vi.fn();
    const port = new FetchModelEvents(fetchFn, () => null, {
      person: () => person,
      channel: browser.make,
      locks: browser.locks,
    });
    const handle = port.open({ event: (e: ModelStreamEvent) => seen.push(e.kind), ended });
    return { seen, ended, handle };
  }

  it('reads one stream for all tabs, and the next tab takes over', async () => {
    const { streams, fetchFn, reads } = server();
    const browser = fakeBrowser();
    const [a, b] = [tab(fetchFn, browser), tab(fetchFn, browser)];
    await tick();
    expect(reads).toHaveBeenCalledTimes(1);
    streams[0].push('slot', { kind: 'slot', slot: {} });
    await tick();
    expect([a.seen, b.seen]).toEqual([['slot'], ['slot']]);

    a.handle.close();
    streams[0].close();
    await tick();
    expect(reads).toHaveBeenCalledTimes(2);
    streams[1].push('switch', { kind: 'switch', switch: {} });
    await tick();
    expect([a.seen, b.seen]).toEqual([['slot'], ['slot', 'switch']]);
    expect(a.ended).not.toHaveBeenCalled();
    b.handle.close();
    streams[1].close();
  });

  it('never shares the events of one person with another', async () => {
    const { streams, fetchFn, reads } = server();
    const browser = fakeBrowser();
    const [a, b] = [tab(fetchFn, browser, 'usr_1'), tab(fetchFn, browser, 'usr_2')];
    await tick();
    expect(reads).toHaveBeenCalledTimes(2);
    streams[0].push('slot', { kind: 'slot', slot: {} });
    await tick();
    expect([a.seen, b.seen]).toEqual([['slot'], []]);
    [a, b].forEach((t) => t.handle.close());
    streams.forEach((s) => s.close());
  });

  it('gives up a stream that went silent, so the store opens it again', async () => {
    vi.useFakeTimers();
    const { fetchFn } = server();
    const only = tab(fetchFn, fakeBrowser());
    await vi.advanceTimersByTimeAsync(STREAM_SILENCE_MS - 1);
    expect(only.ended).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1_000);
    expect(only.ended).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });
});
