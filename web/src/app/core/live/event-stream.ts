/** A stream that sends nothing for this long is dead: Stonks beats every 15 s. */
export const STREAM_SILENCE_MS = 45_000;

/** The part of a fetch answer a stream reader needs. */
export interface StreamAnswer {
  ok: boolean;
  status: number;
  body: { getReader(): ReadableStreamDefaultReader<Uint8Array> } | null;
}

/** The server answered, but not with a stream. */
export class StreamRefused extends Error {
  constructor(readonly status: number) {
    // i18n-ok: for the code that catches it, never shown.
    super(`event stream unavailable (${status})`);
  }
}

/**
 * The text of one event stream as it arrives, for every live stream of the
 * console. The first piece is empty: the stream is open. It ends when the
 * server closes it, throws `StreamRefused` when there is none, and throws
 * when nothing came for `silenceMs`: a connection that died without a word (a
 * laptop that slept, a lost network) would otherwise wait for good. Leaving
 * the loop closes the connection.
 */
export async function* streamText(
  open: (signal: AbortSignal) => Promise<StreamAnswer>,
  outer: AbortSignal,
  silenceMs: number = STREAM_SILENCE_MS,
): AsyncGenerator<string, void, undefined> {
  const watch = silenceWatch(outer, silenceMs);
  try {
    const res = await watch.within(open(watch.signal));
    if (!res.ok || !res.body) throw new StreamRefused(res.status);
    yield '';
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    try {
      for (;;) {
        const { value, done } = await watch.within(reader.read());
        if (done) return;
        yield decoder.decode(value, { stream: true });
      }
    } finally {
      reader.releaseLock?.();
    }
  } finally {
    watch.stop();
  }
}

interface SilenceWatch {
  /** Aborts when the caller stops or the stream fell silent. */
  readonly signal: AbortSignal;
  /** `work`, or a rejection once nothing has come for too long. */
  within<T>(work: Promise<T>): Promise<T>;
  /** Close the connection and stop listening to the caller. */
  stop(): void;
}

/** Ends a stream that sends nothing for `ms`; each answer starts the wait again. */
function silenceWatch(outer: AbortSignal, ms: number): SilenceWatch {
  const abort = new AbortController();
  const stop = () => abort.abort();
  outer.addEventListener('abort', stop, { once: true });
  if (outer.aborted) stop();
  return {
    signal: abort.signal,
    async within(work) {
      let timer: ReturnType<typeof setTimeout> | undefined;
      const silent = new Promise<never>((_, reject) => {
        timer = setTimeout(() => {
          stop();
          reject(new Error('the event stream fell silent'));
        }, ms);
      });
      try {
        return await Promise.race([work, silent]);
      } finally {
        clearTimeout(timer);
        // Aborting rejects the read that lost the race: nobody awaits it.
        work.catch(() => undefined);
      }
    },
    stop() {
      outer.removeEventListener('abort', stop);
      stop();
    },
  };
}
