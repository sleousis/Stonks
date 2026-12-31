import type { ChannelLike, LocksLike } from './console-events.service';

export interface SharedStreamHandlers<T> {
  event(e: T): void;
  /** This tab's stream ended or failed. Never called after `close()`. */
  ended(): void;
}

/**
 * One stream per browser instead of one per tab. A browser allows only 6
 * connections per host on plain HTTP, so tabs that each hold their own would
 * starve every other request, Stop trading included.
 *
 * The tab that holds the Web Lock `name` reads the stream and passes each
 * event to the others over a channel of the same name. When its stream ends
 * or the tab closes, the next tab takes the lock and opens its own. Without
 * Web Locks or a channel every tab reads its own stream.
 *
 * Tabs that share a `name` see the same events, so it must name the person
 * when the events are one person's.
 */
export function openShared<T>(
  name: string,
  openChannel: (name: string) => ChannelLike | null,
  locks: LocksLike | null,
  read: (signal: AbortSignal, event: (e: T) => void) => Promise<void>,
  handlers: SharedStreamHandlers<T>,
): { close(): void } {
  const abort = new AbortController();
  const channel = locks ? openChannel(name) : null;
  let closed = false;
  const close = () => {
    closed = true;
    abort.abort();
    channel?.close();
  };
  const lead = async () => {
    if (closed) return;
    try {
      await read(abort.signal, (e) => {
        if (closed) return;
        channel?.postMessage(e);
        handlers.event(e);
      });
    } catch {
      // The caller opens it again; until then another tab may.
    }
    if (closed) return;
    close();
    handlers.ended();
  };
  if (locks && channel) {
    channel.onmessage = (e) => {
      if (!closed) handlers.event(e.data as T);
    };
    // Waits until this tab holds the lock. A browser that refuses the lock
    // outright leaves this tab with its own stream.
    locks.request(name, { signal: abort.signal }, lead).catch(() => void lead());
  } else {
    void lead();
  }
  return { close };
}
