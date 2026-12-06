import {
  type VideoHandle,
  VideoRefused,
  extractFrames,
  meanAbsDiff,
  pickFrames,
} from './video-frames';

function fakeVideo(
  duration: number,
  scenes: (t: number) => number,
  opts: Partial<VideoHandle> = {},
) {
  const closed = { value: false };
  const handle: VideoHandle = {
    duration,
    width: 1920,
    height: 1080,
    sample: async (t) => new Uint8ClampedArray(64 * 36 * 4).fill(scenes(t)),
    encode: async (t) => new Blob([`frame@${t}`], { type: 'image/jpeg' }),
    close: () => (closed.value = true),
    ...opts,
  };
  return { handle, closed };
}

const file = new File(['x'], 'clip.mp4', { type: 'video/mp4' });

describe('pickFrames', () => {
  it('CHAT-ATT-4: keeps the 8 highest scene changes with a minimum gap, in time order', () => {
    const times = Array.from({ length: 30 }, (_, i) => i);
    const scores = times.map((t) => (t % 4 === 0 ? 100 - t : 1));
    const picked = pickFrames(times, scores, 8, 2);
    expect(picked).toHaveLength(8);
    expect([...picked].sort((a, b) => a - b)).toEqual(picked);
    for (let i = 1; i < picked.length; i++)
      expect(picked[i] - picked[i - 1]).toBeGreaterThanOrEqual(2);
  });

  it('CHAT-ATT-4: flat scores fall back to even spacing', () => {
    const times = Array.from({ length: 40 }, (_, i) => i);
    expect(
      pickFrames(
        times,
        times.map(() => 0),
        8,
        1,
      ),
    ).toEqual([0, 5, 10, 15, 20, 25, 30, 35]);
  });

  it('meanAbsDiff is 0 for equal frames and grows with change', () => {
    const a = new Uint8ClampedArray([0, 0, 0, 255]);
    expect(meanAbsDiff(a, a)).toBe(0);
    expect(meanAbsDiff(a, new Uint8ClampedArray([30, 30, 30, 255]))).toBe(30);
  });
});

describe('extractFrames', () => {
  it('CHAT-ATT-4: samples once a second, reports progress and returns up to 8 JPEG frames', async () => {
    const { handle, closed } = fakeVideo(20, (t) => (t < 10 ? 10 : 200));
    const progress: number[] = [];
    const out = await extractFrames(file, {
      open: async () => handle,
      onProgress: (p) => progress.push(p),
    });
    expect(out.frames.length).toBeGreaterThan(0);
    expect(out.frames.length).toBeLessThanOrEqual(8);
    expect(out.meta).toMatchObject({ name: 'clip.mp4', durationS: 20, width: 1920, height: 1080 });
    expect(out.meta.frameTimes).toHaveLength(out.frames.length);
    expect(progress.at(-1)).toBe(1);
    expect(closed.value).toBe(true);
  });

  it('CHAT-FAIL-28: a video over 60 s is refused before any decoding', async () => {
    const sample = vi.fn();
    const { handle } = fakeVideo(61, () => 0, { sample });
    await expect(extractFrames(file, { open: async () => handle })).rejects.toEqual(
      new VideoRefused('video_too_long', 61),
    );
    expect(sample).not.toHaveBeenCalled();
  });

  it('CHAT-FAIL-28: a video the browser cannot decode is refused with the reason', async () => {
    await expect(
      extractFrames(file, {
        open: async () => {
          throw new Error('MEDIA_ERR_DECODE');
        },
      }),
    ).rejects.toEqual(new VideoRefused('video_unreadable'));
  });

  it('CHAT-FAIL-28: extraction past 30 s stops and is refused', async () => {
    let now = 0;
    const { handle, closed } = fakeVideo(50, () => 0, {
      sample: async () => {
        now += 2000; // Each sample costs 2 s on this old phone.
        return new Uint8ClampedArray(16);
      },
    });
    await expect(
      extractFrames(file, { open: async () => handle, now: () => now, budgetMs: 30_000 }),
    ).rejects.toEqual(new VideoRefused('video_unreadable'));
    expect(closed.value).toBe(true);
  });

  it('CHAT-FAIL-28: Cancel stops the extraction at once', async () => {
    const ctrl = new AbortController();
    const { handle, closed } = fakeVideo(30, () => 0, {
      sample: async () => {
        ctrl.abort();
        return new Uint8ClampedArray(16);
      },
    });
    await expect(
      extractFrames(file, { open: async () => handle, signal: ctrl.signal }),
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(closed.value).toBe(true);
  });
});
