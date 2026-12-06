import { HttpEventType } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { nextRequest } from '../../testing/http';
import { AssistantAttachmentsService, UploadRefused } from './assistant-attachments.service';
import { provideApi } from './provide-api';

describe('AssistantAttachmentsService', () => {
  let controller: HttpTestingController;
  let svc: AssistantAttachmentsService;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    controller = TestBed.inject(HttpTestingController);
    svc = TestBed.inject(AssistantAttachmentsService);
  });
  afterEach(() => controller.verify());

  it('CHAT-ATT-11: uploads the file as multipart with progress and returns its id', async () => {
    const progress: number[] = [];
    const done = svc.upload(
      new File(['abc'], 'a.txt'),
      (p) => progress.push(p),
      new AbortController().signal,
      'c1',
    );
    const req = await nextRequest(controller, '/api/assistant/attachments', 'POST');
    expect(req.request.body).toBeInstanceOf(FormData);
    expect((req.request.body as FormData).get('conversation_id')).toBe('c1');
    req.event({ type: HttpEventType.UploadProgress, loaded: 1, total: 2 });
    req.flush({
      id: 'a1',
      kind: 'text',
      name: 'a.txt',
      sizeBytes: 3,
      mime: 'text/plain',
      createdAt: '',
    });
    expect(await done).toEqual({ id: 'a1', kind: 'text', name: 'a.txt', sizeBytes: 3 });
    expect(progress).toEqual([0.5, 1]);
  });

  it('CHAT-ATT-9: a refusal keeps the server reason code', async () => {
    const done = svc.upload(
      new File(['abc'], 'a.svg'),
      () => undefined,
      new AbortController().signal,
    );
    (await nextRequest(controller, '/api/assistant/attachments', 'POST')).flush(
      { code: 'unsupported_type', detail: 'x' },
      { status: 415, statusText: 'Unsupported' },
    );
    expect(await done.catch((e) => e)).toEqual(new UploadRefused('unsupported_type', 415));
  });

  it('CHAT-ATT-4: video frames go up as frames plus meta JSON', async () => {
    const done = svc.uploadFrames(
      [new Blob(['f'], { type: 'image/jpeg' })],
      { name: 'v.mp4', durationS: 3, width: 2, height: 2, frameTimes: [0] },
      () => undefined,
      new AbortController().signal,
    );
    const req = await nextRequest(controller, '/api/assistant/attachments/video', 'POST');
    const form = req.request.body as FormData;
    expect(form.getAll('frames')).toHaveLength(1);
    expect(JSON.parse(String(form.get('meta')))).toMatchObject({ name: 'v.mp4', frameTimes: [0] });
    req.flush({
      id: 'v1',
      kind: 'video',
      name: 'v.mp4',
      sizeBytes: 1,
      mime: 'image/jpeg',
      createdAt: '',
    });
    expect((await done).kind).toBe('video');
  });

  it('removing a chip aborts its upload', async () => {
    const ctrl = new AbortController();
    const done = svc.upload(new File(['abc'], 'a.txt'), () => undefined, ctrl.signal);
    const req = await nextRequest(controller, '/api/assistant/attachments', 'POST');
    ctrl.abort();
    expect(req.cancelled).toBe(true);
    expect((await done.catch((e) => e)).name).toBe('AbortError');
  });
});
