import type { ChannelLike, LocksLike } from '../app/core/live/console-events.service';

/** A stream body the test pushes events into, and closes. */
export function pushBody() {
  const encoder = new TextEncoder();
  const queue: string[] = [];
  let wake: (() => void) | null = null;
  let closed = false;
  const body = {
    getReader: () =>
      ({
        read: async () => {
          while (!queue.length && !closed) await new Promise<void>((r) => (wake = r));
          const next = queue.shift();
          return next === undefined
            ? { done: true, value: undefined }
            : { done: false, value: encoder.encode(next) };
        },
        releaseLock: () => undefined,
      }) as unknown as ReadableStreamDefaultReader<Uint8Array>,
  };
  return {
    body,
    push(name: string, data: object) {
      queue.push(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`);
      wake?.();
    },
    close() {
      closed = true;
      wake?.();
    },
  };
}

/** Channels of one fake browser: a message reaches every other open channel. */
export function fakeBrowser() {
  const open = new Set<ChannelLike>();
  const names = new Map<ChannelLike, string>();
  const make = (name: string): ChannelLike => {
    const ch: ChannelLike = {
      onmessage: null,
      postMessage(message) {
        for (const other of open) {
          if (other !== ch && names.get(other) === name) other.onmessage?.({ data: message });
        }
      },
      close() {
        open.delete(ch);
      },
    };
    open.add(ch);
    names.set(ch, name);
    return ch;
  };
  // Exclusive locks by name: holders queue in order, aborted waiters drop out.
  const held = new Map<string, Promise<unknown>>();
  const locks: LocksLike = {
    request(name, options, callback) {
      const before = held.get(name) ?? Promise.resolve();
      const run = before.then(() => (options.signal?.aborted ? undefined : callback()));
      held.set(
        name,
        run.catch(() => undefined),
      );
      return run;
    },
  };
  return { make, locks, open };
}
