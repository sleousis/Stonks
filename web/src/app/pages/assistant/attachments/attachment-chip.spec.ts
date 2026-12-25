import { TestBed } from '@angular/core/testing';

import type { AttachmentChip } from '../contracts';
import { COPY } from '../shell/copy';
import { AttachmentChipView, reasonText } from './attachment-chip';

function chip(extra: Partial<AttachmentChip> = {}): AttachmentChip {
  return {
    id: 'c1',
    attachmentId: 'a1',
    kind: 'image',
    name: 'chart.png',
    sizeBytes: 812 * 1024,
    state: 'ready',
    seenByModel: true,
    thumbnailUrl: 'blob:x',
    ...extra,
  };
}

function render(c: AttachmentChip, inputs: Record<string, unknown> = {}) {
  const fixture = TestBed.createComponent(AttachmentChipView);
  fixture.componentRef.setInput('chip', c);
  for (const [k, v] of Object.entries(inputs)) fixture.componentRef.setInput(k, v);
  fixture.detectChanges();
  return { fixture, el: fixture.nativeElement as HTMLElement };
}

describe('AttachmentChipView', () => {
  it('CHAT-CONV-5: shows name, mono size and a thumbnail for images, with a named Remove', () => {
    const { el, fixture } = render(chip());
    expect(el.textContent).toContain('chart.png');
    expect(el.querySelector('.size.num')?.textContent).toContain('812 KB');
    expect(el.querySelector('img')?.getAttribute('src')).toBe('blob:x');
    const remove = el.querySelector<HTMLButtonElement>('button.remove')!;
    expect(remove.getAttribute('aria-label')).toBe('Remove chart.png');
    let removed = false;
    fixture.componentInstance.removed.subscribe(() => (removed = true));
    remove.click();
    expect(removed).toBe(true);
  });

  it('CHAT-ATT-9: a refused chip shows its reason', () => {
    const { el } = render(
      chip({ state: 'refused', reasonCode: 'too_large', sizeBytes: 61 * 1024 * 1024 }),
    );
    expect(el.textContent).toContain('Too large: 61.0 MB. The limit is 50 MB.');
    expect(el.querySelector('[data-state="refused"]')).not.toBeNull();
  });

  it('CHAT-ATT-9: every refusal code maps to its copy row', () => {
    const c = chip();
    expect(reasonText('too_many', c)).toBe(COPY['C-ATT-3']);
    expect(reasonText('unsupported_type', c)).toBe(COPY['C-ATT-5']);
    expect(reasonText('disk_low', c)).toBe(COPY['C-ATT-6']);
    expect(reasonText('scan_unreadable', c)).toBe(COPY['C-ATT-15']);
    expect(reasonText('pdf_locked', c)).toBe(COPY['C-ATT-19']);
    expect(reasonText('bad_encoding', c)).toBe(COPY['C-ATT-20']);
    expect(reasonText('heic_unsupported', c)).toBe(COPY['C-ATT-11']);
    expect(reasonText('video_unreadable', c)).toBe(COPY['C-ATT-10']);
    expect(reasonText('video_reload', c)).toBe(COPY['C-ATT-18']);
    expect(reasonText('upload_failed', c)).toBe(COPY['C-ATT-8']);
    expect(reasonText('anything_new', c)).toBe(COPY['C-ATT-5']);
  });

  it('CHAT-FAIL-27: a failed upload shows Retry', () => {
    const { el, fixture } = render(chip({ state: 'failed', reasonCode: 'upload_failed' }));
    let retried = false;
    fixture.componentInstance.retried.subscribe(() => (retried = true));
    const retry = [...el.querySelectorAll('button')].find(
      (b) => b.textContent?.trim() === 'Retry',
    )!;
    retry.click();
    expect(retried).toBe(true);
    expect(el.textContent).toContain(COPY['C-ATT-8']);
  });

  it('CHAT-ATT-10: with a model that cannot see, an image chip says so and names an installed vision model', () => {
    const { el } = render(chip(), { vision: false, visionModel: 'qwen3.5:9b-q4_K_M' });
    expect(el.textContent).toContain(COPY['C-ATT-7']);
    expect(el.textContent).toContain('Installed vision model: qwen3.5:9b-q4_K_M.');
  });

  it('CHAT-ATT-10: a video chip without vision says only the length and size are sent (C-ATT-14)', () => {
    const { el } = render(chip({ kind: 'video', thumbnailUrl: undefined }), { vision: false });
    expect(el.textContent).toContain(COPY['C-ATT-14']);
  });

  it('CHAT-ATT-10: with vision, no note shows', () => {
    const { el } = render(chip(), { vision: true });
    expect(el.textContent).not.toContain(COPY['C-ATT-7']);
  });

  it('CHAT-FAIL-28: a reading video shows its percent and Cancel', () => {
    const { el } = render(
      chip({ kind: 'video', state: 'reading', progress: 0.42, thumbnailUrl: undefined }),
    );
    expect(el.textContent).toContain('Reading video, 42%.');
    expect([...el.querySelectorAll('button')].some((b) => b.textContent?.trim() === 'Cancel')).toBe(
      true,
    );
    expect(el.querySelector('[role="progressbar"]')?.getAttribute('aria-valuenow')).toBe('42');
  });

  it('CHAT-ATT-12: a chip from an earlier turn offers Include again', () => {
    const { el, fixture } = render(chip({ seenByModel: false }));
    let again = false;
    fixture.componentInstance.includeAgain.subscribe(() => (again = true));
    expect(el.textContent).toContain(COPY['C-ATT-12']);
    [...el.querySelectorAll('button')]
      .find((b) => b.textContent?.trim() === 'Include again')!
      .click();
    expect(again).toBe(true);
  });

  it('C-ATT-17: a chip waiting for the connection says so', () => {
    const { el } = render(chip({ state: 'waiting_online' }));
    expect(el.textContent).toContain(COPY['C-ATT-17']);
  });
});

describe('reasonText', () => {
  it('CHAT-FAIL-28: a long video names its length (C-ATT-4)', () => {
    expect(
      reasonText('video_too_long:74', {
        id: 'v',
        attachmentId: null,
        kind: 'video',
        name: 'v',
        sizeBytes: 1,
        state: 'refused',
        seenByModel: true,
      }),
    ).toBe('Video is 74 s. The limit is 60 s.');
  });
});
