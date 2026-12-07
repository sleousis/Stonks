import { HttpClient, HttpErrorResponse, HttpEventType } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';

import type { Attachment } from '../pages/assistant/shell/models';
import type { VideoMeta } from '../pages/assistant/attachments/video-frames';

const BASE = '/api/assistant/attachments';

/** Why the server refused an upload (spec 5.3: 413, 415, 422, 507 with a reason code). */
export class UploadRefused extends Error {
  constructor(
    readonly code: string,
    readonly status: number,
  ) {
    super(code);
    this.name = 'UploadRefused';
  }
}

interface AttachmentJson {
  id: string;
  kind: 'text' | 'image' | 'video';
  name: string;
  sizeBytes: number;
}

function toAttachment(v: AttachmentJson): Attachment {
  return { id: v.id, kind: v.kind, name: v.name, sizeBytes: v.sizeBytes };
}

function refusal(err: unknown): Error {
  if (err instanceof HttpErrorResponse) {
    const body = err.error as { code?: unknown } | null;
    const code = typeof body?.code === 'string' ? body.code : null;
    if (err.status === 0) return new UploadRefused('upload_failed', 0);
    if (code && code !== 'assistant') return new UploadRefused(code, err.status);
    if (err.status === 413) return new UploadRefused('too_large', 413);
    if (err.status === 415) return new UploadRefused('unsupported_type', 415);
    if (err.status === 507) return new UploadRefused('storage_full', 507);
    return new UploadRefused('upload_failed', err.status);
  }
  return err instanceof Error ? err : new Error(String(err));
}

/**
 * Attachment uploads (CHAT-ATT-11): a file goes up first to its own
 * endpoint and a message refers to it by id, never by inline base64.
 * Uploads use HttpClient directly, not the generated client, because a chip
 * needs upload progress events; the routes and bodies are the generated
 * ones (`uploadAssistantAttachment`, `uploadAssistantVideoFrames`).
 */
@Injectable({ providedIn: 'root' })
export class AssistantAttachmentsService {
  private readonly http = inject(HttpClient);

  upload(
    file: File,
    onProgress: (fraction: number) => void,
    signal: AbortSignal,
    conversationId?: string | null,
  ): Promise<Attachment> {
    const form = new FormData();
    form.append('file', file, file.name);
    if (conversationId) form.append('conversation_id', conversationId);
    return this.post(BASE, form, onProgress, signal);
  }

  uploadFrames(
    frames: readonly Blob[],
    meta: VideoMeta,
    onProgress: (fraction: number) => void,
    signal: AbortSignal,
    conversationId?: string | null,
  ): Promise<Attachment> {
    const form = new FormData();
    frames.forEach((f, i) => form.append('frames', f, `frame-${i}.jpg`));
    form.append('meta', JSON.stringify(meta));
    if (conversationId) form.append('conversation_id', conversationId);
    return this.post(`${BASE}/video`, form, onProgress, signal);
  }

  /** Same-origin URL of a stored file (owner only), for thumbnails of earlier chips. */
  contentUrl(id: string, variant: 'thumb' | 'full' = 'thumb'): string {
    return `${BASE}/${encodeURIComponent(id)}/content?variant=${variant}`;
  }

  async delete(id: string): Promise<void> {
    await new Promise<void>((resolve, reject) =>
      this.http.delete(`${BASE}/${encodeURIComponent(id)}`).subscribe({
        complete: resolve,
        error: (e) => reject(refusal(e)),
      }),
    );
  }

  private post(
    url: string,
    body: FormData,
    onProgress: (fraction: number) => void,
    signal: AbortSignal,
  ): Promise<Attachment> {
    return new Promise<Attachment>((resolve, reject) => {
      if (signal.aborted) {
        reject(new DOMException('Upload cancelled', 'AbortError'));
        return;
      }
      const sub = this.http
        .post<AttachmentJson>(url, body, { observe: 'events', reportProgress: true })
        .subscribe({
          next: (event) => {
            if (event.type === HttpEventType.UploadProgress && event.total) {
              onProgress(Math.min(1, event.loaded / event.total));
            } else if (event.type === HttpEventType.Response && event.body) {
              onProgress(1);
              resolve(toAttachment(event.body));
            }
          },
          error: (err) => reject(refusal(err)),
        });
      signal.addEventListener(
        'abort',
        () => {
          sub.unsubscribe();
          reject(new DOMException('Upload cancelled', 'AbortError'));
        },
        { once: true },
      );
    });
  }
}
