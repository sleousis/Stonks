/**
 * Video key frames, cut in the browser (CHAT-ATT-4, spec D10): the server
 * never decodes video. The clip loads into a hidden <video> from a blob URL,
 * is sampled once a second into a 64 px canvas, each sample is scored by
 * its mean absolute difference from the one before, and the top frames by
 * score (with a minimum gap) are drawn again at up to 1280 px as JPEG 0.85.
 * Flat scores fall back to even spacing. The whole read is bounded by 30 s
 * and can be cancelled (CHAT-FAIL-28).
 */

export interface VideoHandle {
  duration: number;
  width: number;
  height: number;
  /** RGBA pixels of the frame at `t` seconds, at the small sampling size. */
  sample(t: number): Promise<Uint8ClampedArray>;
  /** The frame at `t` as a JPEG, longest side at most `maxSide`. */
  encode(t: number, maxSide: number): Promise<Blob>;
  close(): void;
}

export type VideoRefusalCode = 'video_too_long' | 'video_unreadable';

export class VideoRefused extends Error {
  constructor(
    readonly code: VideoRefusalCode,
    readonly durationS?: number,
  ) {
    super(code);
    this.name = 'VideoRefused';
  }
}

export interface VideoMeta {
  name: string;
  durationS: number;
  width: number;
  height: number;
  frameTimes: number[];
}

export interface ExtractedVideo {
  frames: Blob[];
  meta: VideoMeta;
}

export interface ExtractOptions {
  open?: (file: File, signal?: AbortSignal) => Promise<VideoHandle>;
  onProgress?: (fraction: number) => void;
  signal?: AbortSignal;
  maxFrames?: number;
  maxSeconds?: number;
  budgetMs?: number;
  now?: () => number;
}

export function meanAbsDiff(a: Uint8ClampedArray, b: Uint8ClampedArray): number {
  const n = Math.min(a.length, b.length);
  if (n === 0) return 0;
  let sum = 0;
  let count = 0;
  for (let i = 0; i < n; i += 4) {
    sum += Math.abs(a[i] - b[i]) + Math.abs(a[i + 1] - b[i + 1]) + Math.abs(a[i + 2] - b[i + 2]);
    count += 3;
  }
  return count ? sum / count : 0;
}

/** Times of the frames to keep, in time order. */
export function pickFrames(
  times: readonly number[],
  scores: readonly number[],
  max: number,
  minGap: number,
): number[] {
  if (times.length <= max) return [...times];
  const spread = Math.max(...scores) - Math.min(...scores);
  if (spread < 1e-6) {
    const step = times.length / max;
    return Array.from({ length: max }, (_, i) => times[Math.floor(i * step)]);
  }
  const order = times.map((t, i) => ({ t, s: scores[i] })).sort((a, b) => b.s - a.s || a.t - b.t);
  const kept: number[] = [];
  for (const { t } of order) {
    if (kept.length >= max) break;
    if (kept.every((k) => Math.abs(k - t) >= minGap)) kept.push(t);
  }
  // Too few far-apart peaks: top up with evenly spaced times.
  for (
    let i = 0;
    kept.length < max && i < times.length;
    i += Math.max(1, Math.floor(times.length / max))
  ) {
    if (!kept.includes(times[i])) kept.push(times[i]);
  }
  return kept.sort((a, b) => a - b);
}

function aborted(signal?: AbortSignal): void {
  if (signal?.aborted) throw new DOMException('Reading stopped', 'AbortError');
}

export async function extractFrames(
  file: File,
  opts: ExtractOptions = {},
): Promise<ExtractedVideo> {
  const now = opts.now ?? (() => performance.now());
  const budget = opts.budgetMs ?? 30_000;
  const maxSeconds = opts.maxSeconds ?? 60;
  const maxFrames = opts.maxFrames ?? 8;
  const started = now();
  let handle: VideoHandle;
  try {
    handle = await (opts.open ?? openInBrowser)(file, opts.signal);
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') throw err;
    throw new VideoRefused('video_unreadable');
  }
  try {
    if (!Number.isFinite(handle.duration) || handle.duration <= 0) {
      throw new VideoRefused('video_unreadable');
    }
    if (handle.duration > maxSeconds) throw new VideoRefused('video_too_long', handle.duration);
    const times: number[] = [];
    for (let t = 0; t < handle.duration; t += 1) times.push(Math.min(t, handle.duration - 0.05));
    const scores: number[] = [];
    let prev: Uint8ClampedArray | null = null;
    const total = times.length + maxFrames;
    for (let i = 0; i < times.length; i++) {
      aborted(opts.signal);
      if (now() - started > budget) throw new VideoRefused('video_unreadable');
      const px = await handle.sample(times[i]);
      aborted(opts.signal);
      scores.push(prev ? meanAbsDiff(prev, px) : 0);
      prev = px;
      opts.onProgress?.((i + 1) / total);
    }
    const chosen = pickFrames(
      times,
      scores,
      maxFrames,
      Math.max(1, handle.duration / (maxFrames * 2)),
    );
    const frames: Blob[] = [];
    for (const [j, t] of chosen.entries()) {
      aborted(opts.signal);
      if (now() - started > budget) throw new VideoRefused('video_unreadable');
      frames.push(await handle.encode(t, 1280));
      opts.onProgress?.((times.length + j + 1) / (times.length + chosen.length));
    }
    opts.onProgress?.(1);
    return {
      frames,
      meta: {
        name: file.name,
        durationS: handle.duration,
        width: handle.width,
        height: handle.height,
        frameTimes: chosen,
      },
    };
  } finally {
    handle.close();
  }
}

/** The browser implementation: a hidden <video> and two canvases. */
export async function openInBrowser(file: File, signal?: AbortSignal): Promise<VideoHandle> {
  const url = URL.createObjectURL(file);
  const video = document.createElement('video');
  video.muted = true;
  video.playsInline = true;
  video.preload = 'auto';
  video.src = url;
  const close = () => {
    video.removeAttribute('src');
    video.load();
    URL.revokeObjectURL(url);
  };
  const once = (ok: string, timeoutMs: number) =>
    new Promise<void>((resolve, reject) => {
      const timer = setTimeout(() => done(new Error('timeout')), timeoutMs);
      const onOk = () => done();
      const onErr = () => done(new Error('decode'));
      const onAbort = () => done(new DOMException('Reading stopped', 'AbortError'));
      function done(err?: Error): void {
        clearTimeout(timer);
        video.removeEventListener(ok, onOk);
        video.removeEventListener('error', onErr);
        signal?.removeEventListener('abort', onAbort);
        if (err) reject(err);
        else resolve();
      }
      video.addEventListener(ok, onOk, { once: true });
      video.addEventListener('error', onErr, { once: true });
      signal?.addEventListener('abort', onAbort, { once: true });
    });
  try {
    await once('loadeddata', 10_000);
  } catch (err) {
    close();
    throw err;
  }
  const small = document.createElement('canvas');
  small.width = 64;
  small.height = Math.max(1, Math.round((64 * video.videoHeight) / Math.max(1, video.videoWidth)));
  const sctx = small.getContext('2d', { willReadFrequently: true });
  const seek = async (t: number) => {
    video.currentTime = t;
    await once('seeked', 5_000);
  };
  return {
    duration: video.duration,
    width: video.videoWidth,
    height: video.videoHeight,
    async sample(t) {
      await seek(t);
      if (!sctx) throw new Error('no canvas');
      sctx.drawImage(video, 0, 0, small.width, small.height);
      return sctx.getImageData(0, 0, small.width, small.height).data;
    },
    async encode(t, maxSide) {
      await seek(t);
      const scale = Math.min(1, maxSide / Math.max(video.videoWidth, video.videoHeight));
      const big = document.createElement('canvas');
      big.width = Math.round(video.videoWidth * scale);
      big.height = Math.round(video.videoHeight * scale);
      big.getContext('2d')?.drawImage(video, 0, 0, big.width, big.height);
      return new Promise<Blob>((resolve, reject) =>
        big.toBlob((b) => (b ? resolve(b) : reject(new Error('encode'))), 'image/jpeg', 0.85),
      );
    },
    close,
  };
}
