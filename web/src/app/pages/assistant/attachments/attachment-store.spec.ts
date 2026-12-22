import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';

import {
  AssistantAttachmentsService,
  UploadRefused,
} from '../../../api/assistant-attachments.service';
import { ConnectivityService } from '../../../core/pwa/connectivity.service';
import { tick } from '../../../../testing/http';
import {
  AttachmentStore,
  FRAME_EXTRACTOR,
  HEIC_CONVERTER,
  VIDEO_MARKER_KEY,
} from './attachment-store';
import { VideoRefused } from './video-frames';

const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 0]);
const png = (name = 'chart.png', size?: number) => {
  const f = new File([PNG], name, { type: 'image/png' });
  if (size) Object.defineProperty(f, 'size', { value: size });
  return f;
};
const txt = (name = 'notes.txt') =>
  new File(['ticker,close\nAAPL.US,1'], name, { type: 'text/plain' });
const mp4 = () => new File([new TextEncoder().encode('\0\0\0 ftypisom....')], 'clip.mp4');
const heic = () => new File([new TextEncoder().encode('\0\0\0 ftypheic....')], 'IMG_1.HEIC');

async function settle(): Promise<void> {
  for (let i = 0; i < 8; i++) await tick();
}

describe('AttachmentStore', () => {
  let store: AttachmentStore;
  let upload: ReturnType<typeof vi.fn>;
  let uploadFrames: ReturnType<typeof vi.fn>;
  let extract: ReturnType<typeof vi.fn>;
  let convert: ReturnType<typeof vi.fn>;
  const online = signal(true);
  let n = 0;

  beforeEach(() => {
    n = 0;
    online.set(true);
    sessionStorage.clear();
    upload = vi.fn(async (file: File, onProgress: (p: number) => void) => {
      onProgress(0.5);
      return { id: `att-${++n}`, kind: 'image', name: file.name, sizeBytes: file.size };
    });
    uploadFrames = vi.fn(async () => ({
      id: 'vid-1',
      kind: 'video',
      name: 'clip.mp4',
      sizeBytes: 9,
    }));
    extract = vi.fn(async (_f: File, opts: { onProgress?: (p: number) => void }) => {
      opts.onProgress?.(0.4);
      return {
        frames: [new Blob(['a'])],
        meta: { name: 'clip.mp4', durationS: 4, width: 1, height: 1, frameTimes: [0] },
      };
    });
    convert = vi.fn(async () => null);
    (URL as unknown as { createObjectURL: unknown }).createObjectURL = vi.fn(() => 'blob:thumb');
    (URL as unknown as { revokeObjectURL: unknown }).revokeObjectURL = vi.fn();
    TestBed.configureTestingModule({
      providers: [
        AttachmentStore,
        {
          provide: AssistantAttachmentsService,
          useValue: {
            upload,
            uploadFrames,
            contentUrl: (id: string) => `/api/assistant/attachments/${id}/content?variant=thumb`,
          },
        },
        { provide: ConnectivityService, useValue: { online } },
        { provide: FRAME_EXTRACTOR, useValue: extract },
        { provide: HEIC_CONVERTER, useValue: convert },
      ],
    });
    store = TestBed.inject(AttachmentStore);
  });

  it('CHAT-CONV-5: a pasted or dropped image becomes a chip with name, size and a thumbnail', async () => {
    store.addFiles('c1', [png()]);
    expect(store.chips('c1')()[0]).toMatchObject({ name: 'chart.png', kind: 'image' });
    await settle();
    const chip = store.chips('c1')()[0];
    expect(chip).toMatchObject({
      state: 'ready',
      attachmentId: 'att-1',
      thumbnailUrl: 'blob:thumb',
    });
    expect(chip.sizeBytes).toBe(PNG.length);
  });

  it('CHAT-CONV-5: a chip can be removed, and its thumbnail URL is released', async () => {
    store.addFiles('c1', [png()]);
    await settle();
    store.remove('c1', store.chips('c1')()[0].id);
    expect(store.chips('c1')()).toEqual([]);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:thumb');
  });

  it('CHAT-PHONE-9: a pasted screenshot becomes an image chip', async () => {
    store.addFiles('c1', [png('image.png')]);
    await settle();
    expect(store.chips('c1')()[0]).toMatchObject({ kind: 'image', state: 'ready' });
  });

  it('CHAT-ATT-11: files upload first and the message refers to them by id', async () => {
    store.addFiles('c1', [png(), txt()]);
    await settle();
    expect(upload).toHaveBeenCalledTimes(2);
    expect(store.takeReady('c1')).toEqual(['att-1', 'att-2']);
    expect(store.chips('c1')()).toEqual([]);
  });

  it('CHAT-ATT-9: a refused file shows its reason on the chip and the rest still sends', async () => {
    store.addFiles('c1', [png('big.png', 60 * 1024 * 1024), txt()]);
    await settle();
    const [big, ok] = store.chips('c1')();
    expect(big).toMatchObject({ state: 'refused', reasonCode: 'too_large' });
    expect(ok.state).toBe('ready');
    expect(store.takeReady('c1')).toEqual(['att-1']);
    expect(
      store
        .chips('c1')()
        .map((c) => c.name),
    ).toEqual(['big.png']);
  });

  it('CHAT-ATT-9: the sixth file of a message is refused as too many', async () => {
    store.addFiles('c1', [txt('1'), txt('2'), txt('3'), txt('4'), txt('5'), txt('6')]);
    await settle();
    expect(store.chips('c1')()[5]).toMatchObject({ state: 'refused', reasonCode: 'too_many' });
  });

  it('CHAT-ATT-9: a refusal from the server keeps its reason code', async () => {
    upload.mockRejectedValueOnce(new UploadRefused('disk_low', 507));
    store.addFiles('c1', [txt()]);
    await settle();
    expect(store.chips('c1')()[0]).toMatchObject({ state: 'refused', reasonCode: 'disk_low' });
  });

  it('CHAT-ATT-18: a PDF uploads as a text chip', async () => {
    store.addFiles('c1', [new File([new TextEncoder().encode('%PDF-1.7')], 'a.pdf')]);
    await settle();
    expect(store.chips('c1')()[0]).toMatchObject({ kind: 'text' });
    expect(upload).toHaveBeenCalled();
  });

  it('CHAT-ATT-18: a scan the server could not read keeps its reason on the chip', async () => {
    upload.mockRejectedValueOnce(new UploadRefused('scan_unreadable', 422));
    store.addFiles('c1', [new File([new TextEncoder().encode('%PDF-1.7')], 'scan.pdf')]);
    await settle();
    expect(store.chips('c1')()[0]).toMatchObject({
      state: 'refused',
      reasonCode: 'scan_unreadable',
    });
  });

  it('CHAT-FAIL-27: a failed upload shows Retry, and Retry uploads again', async () => {
    upload.mockRejectedValueOnce(new UploadRefused('upload_failed', 0));
    store.addFiles('c1', [txt()]);
    await settle();
    const chip = store.chips('c1')()[0];
    expect(chip).toMatchObject({ state: 'failed', reasonCode: 'upload_failed' });
    store.retry('c1', chip.id);
    await settle();
    expect(store.chips('c1')()[0].state).toBe('ready');
  });

  it('CHAT-FAIL-27: pendingCount counts uploads still running, so Send holds', async () => {
    let finish!: () => void;
    upload.mockImplementationOnce(
      () =>
        new Promise(
          (resolve) => (finish = () => resolve({ id: 'x', kind: 'text', name: 'n', sizeBytes: 1 })),
        ),
    );
    store.addFiles('c1', [txt()]);
    await settle();
    expect(store.pendingCount('c1')()).toBe(1);
    finish();
    await settle();
    expect(store.pendingCount('c1')()).toBe(0);
  });

  it('C-ATT-17: offline, a chip waits and uploads when the connection returns', async () => {
    online.set(false);
    store.addFiles('c1', [txt()]);
    await settle();
    expect(store.chips('c1')()[0].state).toBe('waiting_online');
    expect(upload).not.toHaveBeenCalled();
    online.set(true);
    TestBed.tick();
    await settle();
    expect(store.chips('c1')()[0].state).toBe('ready');
  });

  it('CHAT-ATT-13: a HEIC photo the browser can convert goes up as JPEG', async () => {
    convert.mockResolvedValueOnce(new File([PNG], 'IMG_1.jpg', { type: 'image/jpeg' }));
    store.addFiles('c1', [heic()]);
    await settle();
    expect(upload.mock.calls[0][0].name).toBe('IMG_1.jpg');
    expect(store.chips('c1')()[0].state).toBe('ready');
  });

  it('CHAT-ATT-13: a HEIC photo that cannot be converted is refused with C-ATT-11', async () => {
    store.addFiles('c1', [heic()]);
    await settle();
    expect(store.chips('c1')()[0]).toMatchObject({
      state: 'refused',
      reasonCode: 'heic_unsupported',
    });
  });

  it('CHAT-ATT-4: a video is cut into frames in the browser and only frames upload', async () => {
    store.addFiles('c1', [mp4()]);
    await settle();
    expect(extract).toHaveBeenCalled();
    expect(uploadFrames).toHaveBeenCalled();
    expect(upload).not.toHaveBeenCalled();
    expect(store.chips('c1')()[0]).toMatchObject({
      kind: 'video',
      state: 'ready',
      attachmentId: 'vid-1',
    });
  });

  it('CHAT-FAIL-28: a video the browser cannot read is refused on its chip', async () => {
    extract.mockRejectedValueOnce(new VideoRefused('video_unreadable'));
    store.addFiles('c1', [mp4()]);
    await settle();
    expect(store.chips('c1')()[0]).toMatchObject({
      state: 'refused',
      reasonCode: 'video_unreadable',
    });
  });

  it('CHAT-FAIL-28: Cancel during extraction removes the chip', async () => {
    let seen: AbortSignal | undefined;
    extract.mockImplementationOnce(
      (_f: File, opts: { signal?: AbortSignal }) =>
        new Promise((_r, reject) => {
          seen = opts.signal;
          opts.signal?.addEventListener('abort', () => reject(new DOMException('x', 'AbortError')));
        }),
    );
    store.addFiles('c1', [mp4()]);
    await settle();
    store.remove('c1', store.chips('c1')()[0].id);
    await settle();
    expect(seen?.aborted).toBe(true);
    expect(store.chips('c1')()).toEqual([]);
  });

  it('C-ATT-18: a reload during extraction shows Reading stopped', () => {
    sessionStorage.setItem(
      VIDEO_MARKER_KEY,
      JSON.stringify([{ key: 'c1', name: 'clip.mp4', size: 9 }]),
    );
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        AttachmentStore,
        { provide: AssistantAttachmentsService, useValue: { upload, uploadFrames } },
        { provide: ConnectivityService, useValue: { online } },
      ],
    });
    const fresh = TestBed.inject(AttachmentStore);
    expect(fresh.chips('c1')()[0]).toMatchObject({ state: 'refused', reasonCode: 'video_reload' });
  });

  it('CHAT-CONV-6: addText turns pasted long text into a text chip', async () => {
    store.addText('c1', 'Pasted text.txt', 'x'.repeat(9000));
    await settle();
    expect(store.chips('c1')()[0]).toMatchObject({
      kind: 'text',
      state: 'ready',
      name: 'Pasted text.txt',
    });
  });

  it('CHAT-QUEUE-3: restore puts chips back by attachment id with their names', async () => {
    store.addFiles('c1', [png()]);
    await settle();
    const ids = store.takeReady('c1');
    store.restore('c1', ids);
    expect(store.chips('c1')()[0]).toMatchObject({
      attachmentId: 'att-1',
      name: 'chart.png',
      state: 'ready',
    });
  });

  it('CHAT-ATT-12: Include again restores an earlier image by its stored name, size and thumbnail', () => {
    store.restore(
      'c1',
      ['att_9'],
      [{ id: 'att_9', kind: 'image', name: 'chart.png', sizeBytes: 2048 }],
    );
    expect(store.chips('c1')()[0]).toMatchObject({
      attachmentId: 'att_9',
      kind: 'image',
      name: 'chart.png',
      sizeBytes: 2048,
      state: 'ready',
      seenByModel: true,
      thumbnailUrl: '/api/assistant/attachments/att_9/content?variant=thumb',
    });
  });

  it('keeps each composer key separate', async () => {
    store.addFiles('a', [txt()]);
    await settle();
    expect(store.chips('b')()).toEqual([]);
  });
});
