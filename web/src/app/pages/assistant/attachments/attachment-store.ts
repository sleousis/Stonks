import {
  DestroyRef,
  Injectable,
  InjectionToken,
  type Signal,
  type WritableSignal,
  computed,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';

import {
  AssistantAttachmentsService,
  UploadRefused,
} from '../../../api/assistant-attachments.service';
import { ConnectivityService } from '../../../core/pwa/connectivity.service';
import type { AttachmentChip, AttachmentRef, AttachmentsPort, ChipKind } from '../contracts';
import { type AttachmentLimits, DEFAULT_LIMITS } from '../shell/models';
import { SNIFF_BYTES, type Sniffed, checkFile, sniff } from './limits';
import {
  type ExtractOptions,
  type ExtractedVideo,
  VideoRefused,
  extractFrames,
} from './video-frames';
import { t } from '../../../core/i18n/translate';
import { jsonCodec, readStored, removeStored, writeStored } from '../../../core/storage/stored';

/** Cuts a video into frames (tests swap it). */
export const FRAME_EXTRACTOR = new InjectionToken<
  (file: File, opts: ExtractOptions) => Promise<ExtractedVideo>
>('FRAME_EXTRACTOR', { factory: () => extractFrames });

/**
 * Turns a HEIC photo into a JPEG on a canvas where the browser can decode
 * HEIC (Safari can), else null (CHAT-ATT-13).
 */
export const HEIC_CONVERTER = new InjectionToken<(file: File) => Promise<File | null>>(
  'HEIC_CONVERTER',
  { factory: () => heicToJpeg },
);

export async function heicToJpeg(file: File): Promise<File | null> {
  try {
    if (typeof createImageBitmap !== 'function') return null;
    const bitmap = await createImageBitmap(file);
    const canvas = document.createElement('canvas');
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
    canvas.getContext('2d')?.drawImage(bitmap, 0, 0);
    bitmap.close();
    const blob = await new Promise<Blob | null>((r) => canvas.toBlob(r, 'image/jpeg', 0.9));
    return blob
      ? new File([blob], file.name.replace(/\.(heic|heif)$/i, '.jpg'), { type: 'image/jpeg' })
      : null;
  } catch {
    return null;
  }
}

/** sessionStorage list of videos being read, so a reload can say so (C-ATT-18). */
export const VIDEO_MARKER_KEY = 'stonks.assistant.video-reading';

interface VideoMarker {
  key: string;
  name: string;
  size: number;
}

const VIDEO_MARKERS = jsonCodec<VideoMarker[]>((v) =>
  Array.isArray(v) ? (v as VideoMarker[]) : undefined,
);

interface Entry {
  chip: AttachmentChip;
  file: File | null;
  ctrl: AbortController | null;
}

let seq = 0;

/**
 * The composer's attachments (ATTACHMENTS_PORT, spec 9.10). Each file is
 * checked by its first bytes and the limits, then uploads at once to its
 * own endpoint (CHAT-ATT-11); images get a blob thumbnail (CHAT-CONV-5);
 * videos are cut into frames in the browser (CHAT-ATT-4). A refused or
 * failed chip keeps its reason and never blocks the rest of the message
 * (CHAT-ATT-9). Offline, chips wait and upload when the connection returns
 * (C-ATT-17). Every step is bounded: uploads can be cancelled by removing
 * the chip, video reading stops after 30 s.
 */
@Injectable()
export class AttachmentStore implements AttachmentsPort {
  private readonly api = inject(AssistantAttachmentsService);
  private readonly connectivity = inject(ConnectivityService);
  private readonly extract = inject(FRAME_EXTRACTOR);
  private readonly heic = inject(HEIC_CONVERTER);

  private readonly trays = new Map<string, WritableSignal<readonly Entry[]>>();
  private readonly pending = new Map<string, Signal<number>>();
  private readonly views = new Map<string, Signal<readonly AttachmentChip[]>>();
  /** Chips seen in this session by attachment id, so restore() can show them again. */
  private readonly known = new Map<string, AttachmentChip>();

  /** Limits from the status view; the server enforces the same. */
  readonly limits = signal<AttachmentLimits>(DEFAULT_LIMITS);
  /** The open chat's id, sent with uploads so the server can file them. */
  conversationId: string | null = null;

  constructor() {
    this.recoverInterruptedVideos();
    effect(() => {
      if (!this.connectivity.online()) return;
      untracked(() => this.flushWaiting());
    });
    inject(DestroyRef, { optional: true })?.onDestroy(() => {
      for (const tray of this.trays.values()) {
        for (const e of tray()) {
          e.ctrl?.abort();
          this.revoke(e.chip);
        }
      }
    });
  }

  chips(key: string): Signal<readonly AttachmentChip[]> {
    let view = this.views.get(key);
    if (!view) {
      const tray = this.tray(key);
      view = computed(() => tray().map((e) => e.chip));
      this.views.set(key, view);
    }
    return view;
  }

  pendingCount(key: string): Signal<number> {
    let count = this.pending.get(key);
    if (!count) {
      const tray = this.tray(key);
      count = computed(
        () =>
          tray().filter((e) => ['reading', 'uploading', 'waiting_online'].includes(e.chip.state))
            .length,
      );
      this.pending.set(key, count);
    }
    return count;
  }

  addFiles(key: string, files: readonly File[]): void {
    for (const file of files) void this.add(key, file);
  }

  addText(key: string, name: string, text: string): void {
    void this.add(key, new File([text], name, { type: 'text/plain' }));
  }

  takeReady(key: string): readonly string[] {
    const tray = this.tray(key);
    const ready = tray().filter((e) => e.chip.state === 'ready' && e.chip.attachmentId);
    tray.set(tray().filter((e) => !ready.includes(e)));
    return ready.map((e) => e.chip.attachmentId!);
  }

  restore(key: string, attachmentIds: readonly string[], refs?: readonly AttachmentRef[]): void {
    const tray = this.tray(key);
    const have = new Set(tray().map((e) => e.chip.attachmentId));
    const named = new Map((refs ?? []).map((r) => [r.id, r]));
    const back: Entry[] = attachmentIds
      .filter((id) => !have.has(id))
      .map((id) => {
        const seen = this.known.get(id);
        const ref = named.get(id);
        const chip: AttachmentChip = seen
          ? { ...seen, state: 'ready', progress: undefined }
          : {
              id,
              attachmentId: id,
              kind: ref?.kind ?? 'text',
              name: ref?.name || t('Attachment'),
              sizeBytes: ref?.sizeBytes ?? 0,
              state: 'ready',
              seenByModel: true,
              // a stored file's thumbnail, served to its owner only (CHAT-ATT-7)
              ...(ref?.kind === 'image' ? { thumbnailUrl: this.api.contentUrl(id, 'thumb') } : {}),
            };
        return { chip, file: null, ctrl: null };
      });
    tray.set([...tray(), ...back]);
  }

  remove(key: string, chipId: string): void {
    const tray = this.tray(key);
    const entry = tray().find((e) => e.chip.id === chipId);
    if (!entry) return;
    entry.ctrl?.abort();
    this.revoke(entry.chip);
    tray.set(tray().filter((e) => e !== entry));
  }

  /** Upload a failed chip again (CHAT-FAIL-27). */
  retry(key: string, chipId: string): void {
    const entry = this.tray(key)().find((e) => e.chip.id === chipId);
    if (!entry?.file || entry.chip.state !== 'failed') return;
    void this.upload(key, entry.chip.id, entry.file, entry.chip.kind);
  }

  // ---- internals ------------------------------------------------------------------

  private tray(key: string): WritableSignal<readonly Entry[]> {
    let tray = this.trays.get(key);
    if (!tray) {
      tray = signal<readonly Entry[]>([]);
      this.trays.set(key, tray);
    }
    return tray;
  }

  private patch(
    key: string,
    chipId: string,
    change: Partial<AttachmentChip>,
    extra: Partial<Entry> = {},
  ): void {
    const tray = this.tray(key);
    tray.set(
      tray().map((e) =>
        e.chip.id === chipId ? { ...e, ...extra, chip: { ...e.chip, ...change } } : e,
      ),
    );
  }

  private alive(key: string, chipId: string): boolean {
    return this.tray(key)().some((e) => e.chip.id === chipId);
  }

  private async add(key: string, original: File): Promise<void> {
    const chipId = `chip-${++seq}`;
    const counted = this.tray(key)().filter((e) => e.chip.state !== 'refused').length;
    const chip: AttachmentChip = {
      id: chipId,
      attachmentId: null,
      kind: kindFromType(original),
      name: original.name || t('Pasted file'),
      sizeBytes: original.size,
      state: 'reading',
      seenByModel: true,
    };
    this.tray(key).set([...this.tray(key)(), { chip, file: original, ctrl: null }]);

    let kind: Sniffed;
    try {
      kind = sniff(new Uint8Array(await readHead(original)));
    } catch {
      kind = 'refused';
    }
    if (!this.alive(key, chipId)) return;
    let file = original;
    if (kind === 'heic') {
      const jpeg = await this.heic(original);
      if (!this.alive(key, chipId)) return;
      if (jpeg) {
        file = jpeg;
        kind = 'image';
      }
    }
    const refused = checkFile(file, kind, counted, this.limits());
    if (refused) {
      this.patch(key, chipId, {
        state: 'refused',
        reasonCode: refused.code,
        kind: chipKind(kind, chip.kind),
      });
      return;
    }
    const k = chipKind(kind, chip.kind);
    const thumb =
      k === 'image' && typeof URL.createObjectURL === 'function'
        ? URL.createObjectURL(file)
        : undefined;
    this.patch(
      key,
      chipId,
      { kind: k, name: file.name, sizeBytes: file.size, thumbnailUrl: thumb },
      { file },
    );
    await this.upload(key, chipId, file, k);
  }

  private async upload(key: string, chipId: string, file: File, kind: ChipKind): Promise<void> {
    if (!this.connectivity.online()) {
      this.patch(key, chipId, { state: 'waiting_online', reasonCode: undefined });
      return;
    }
    const ctrl = new AbortController();
    this.patch(
      key,
      chipId,
      { state: kind === 'video' ? 'reading' : 'uploading', progress: 0, reasonCode: undefined },
      { ctrl },
    );
    try {
      let stored;
      if (kind === 'video') {
        const marker = { key, name: file.name, size: file.size };
        this.mark(marker, true);
        let video: ExtractedVideo;
        try {
          video = await this.extract(file, {
            signal: ctrl.signal,
            maxSeconds: this.limits().maxVideoSeconds,
            maxFrames: this.limits().maxFrames,
            onProgress: (p) => this.patch(key, chipId, { progress: p }),
          });
        } finally {
          this.mark(marker, false);
        }
        this.patch(key, chipId, { state: 'uploading', progress: 0 });
        stored = await this.api.uploadFrames(
          video.frames,
          video.meta,
          (p) => this.patch(key, chipId, { progress: p }),
          ctrl.signal,
          this.conversationId,
        );
      } else {
        stored = await this.api.upload(
          file,
          (p) => this.patch(key, chipId, { progress: p }),
          ctrl.signal,
          this.conversationId,
        );
      }
      if (!this.alive(key, chipId)) return;
      this.patch(
        key,
        chipId,
        { state: 'ready', attachmentId: stored.id, progress: 1 },
        { ctrl: null },
      );
      const chip = this.tray(key)().find((e) => e.chip.id === chipId)?.chip;
      if (chip) this.known.set(stored.id, chip);
    } catch (err) {
      if (!this.alive(key, chipId)) return;
      if (err instanceof DOMException && err.name === 'AbortError') return;
      if (err instanceof VideoRefused) {
        this.patch(
          key,
          chipId,
          {
            state: 'refused',
            reasonCode: err.durationS ? `${err.code}:${Math.round(err.durationS)}` : err.code,
          },
          { ctrl: null },
        );
      } else if (
        err instanceof UploadRefused &&
        err.code !== 'upload_failed' &&
        err.status !== 0 &&
        err.status < 500
      ) {
        this.patch(key, chipId, { state: 'refused', reasonCode: err.code }, { ctrl: null });
      } else if (err instanceof UploadRefused && err.status === 507) {
        this.patch(key, chipId, { state: 'refused', reasonCode: err.code }, { ctrl: null });
      } else {
        this.patch(key, chipId, { state: 'failed', reasonCode: 'upload_failed' }, { ctrl: null });
      }
    }
  }

  private flushWaiting(): void {
    for (const [key, tray] of this.trays) {
      for (const e of tray()) {
        if (e.chip.state === 'waiting_online' && e.file)
          void this.upload(key, e.chip.id, e.file, e.chip.kind);
      }
    }
  }

  private revoke(chip: AttachmentChip): void {
    if (chip.thumbnailUrl?.startsWith('blob:') && typeof URL.revokeObjectURL === 'function') {
      URL.revokeObjectURL(chip.thumbnailUrl);
    }
  }

  private mark(marker: VideoMarker, on: boolean): void {
    const list = readStored(VIDEO_MARKER_KEY, VIDEO_MARKERS, [], 'session');
    const rest = list.filter((m) => !(m?.key === marker.key && m?.name === marker.name));
    const next = on ? [...rest, marker] : rest;
    // Storage off (private mode): the reload note is a nicety.
    writeStored(VIDEO_MARKER_KEY, next.length ? next : null, VIDEO_MARKERS, 'session');
  }

  private recoverInterruptedVideos(): void {
    const list = readStored(VIDEO_MARKER_KEY, VIDEO_MARKERS, [], 'session');
    removeStored(VIDEO_MARKER_KEY, 'session');
    for (const m of list) {
      const tray = this.tray(String(m.key));
      tray.set([
        ...tray(),
        {
          chip: {
            id: `chip-${++seq}`,
            attachmentId: null,
            kind: 'video',
            name: String(m.name),
            sizeBytes: Number(m.size) || 0,
            state: 'refused',
            reasonCode: 'video_reload',
            seenByModel: true,
          },
          file: null,
          ctrl: null,
        },
      ]);
    }
  }
}

async function readHead(file: File): Promise<ArrayBuffer> {
  const slice = file.slice(0, SNIFF_BYTES);
  if (typeof slice.arrayBuffer === 'function') return slice.arrayBuffer();
  return new Response(slice).arrayBuffer();
}

function kindFromType(file: File): ChipKind {
  if (file.type.startsWith('image/')) return 'image';
  if (file.type.startsWith('video/')) return 'video';
  return 'text';
}

function chipKind(kind: Sniffed, fallback: ChipKind): ChipKind {
  if (kind === 'image' || kind === 'heic') return 'image';
  if (kind === 'video') return 'video';
  if (kind === 'text' || kind === 'pdf') return 'text'; // a PDF reaches the model as text
  return fallback;
}
