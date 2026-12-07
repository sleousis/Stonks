import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';

import { STATUS_PORT } from '../contracts';
import { COPY } from '../shell/copy';
import { SheetStack } from '../shell/sheet-stack';
import { AttachMenu, AttachmentTray, cameraBlocked } from './attach-menu';
import { AttachmentStore } from './attachment-store';

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.setAttribute('open', '');
  };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.removeAttribute('open');
  };
});

// A stubbed global, restored after each test: a leaked matchMedia changes
// motion and layout checks in specs that run later in the same worker.
afterEach(() => vi.unstubAllGlobals());

function setPhone(phone: boolean): void {
  vi.stubGlobal('matchMedia', (q: string) => ({
    matches: phone && q.includes('max-width'),
    media: q,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
}

describe('AttachMenu', () => {
  let addFiles: ReturnType<typeof vi.fn>;

  function mount() {
    addFiles = vi.fn();
    TestBed.configureTestingModule({
      providers: [SheetStack, { provide: AttachmentStore, useValue: { addFiles } }],
    });
    const fixture = TestBed.createComponent(AttachMenu);
    fixture.componentRef.setInput('composerKey', 'new');
    fixture.detectChanges();
    (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('.plus')!.click();
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  const rows = (el: HTMLElement) =>
    [...el.querySelectorAll('.row')].map((r) => r.textContent?.trim());

  it('CHAT-PHONE-9: phones get Camera, Photos, Files and Tools', () => {
    setPhone(true);
    expect(rows(mount().el)).toEqual(['Camera', 'Photos', 'Files', 'Tools']);
  });

  it('CHAT-PHONE-9: desktops get Files and Tools, with the limits line (C-ATT-1)', () => {
    setPhone(false);
    const { el } = mount();
    expect(rows(el)).toEqual(['Files', 'Tools']);
    expect(el.querySelector('.limits')?.textContent).toBe(COPY['C-ATT-1']);
  });

  it('CHAT-ATT-13: the camera input takes only formats the browser can upload', () => {
    setPhone(true);
    const { el } = mount();
    const cam = el.querySelector<HTMLInputElement>('input[capture]')!;
    expect(cam.accept).toBe('image/jpeg,image/png,image/webp');
  });

  it('CHAT-PHONE-9: chosen files go to the store for this composer', () => {
    setPhone(false);
    const { el } = mount();
    const input = el.querySelector<HTMLInputElement>('input[multiple]:not([capture])')!;
    const file = new File(['x'], 'a.txt', { type: 'text/plain' });
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new Event('change'));
    expect(addFiles).toHaveBeenCalledWith('new', [file]);
  });

  it('CHAT-PHONE-9: a blocked camera says C-ATT-16', async () => {
    expect(
      await cameraBlocked({
        permissions: { query: async () => ({ state: 'denied' }) },
      } as unknown as Navigator),
    ).toBe(true);
    expect(
      await cameraBlocked({
        permissions: {
          query: async () => {
            throw new Error('no');
          },
        },
      } as unknown as Navigator),
    ).toBe(false);
  });
});

describe('AttachmentTray', () => {
  it('CHAT-ATT-9: lists the chips of its composer', () => {
    const chips = signal([
      {
        id: 'c1',
        attachmentId: null,
        kind: 'image' as const,
        name: 'chart.png',
        sizeBytes: 2048,
        state: 'uploading' as const,
        progress: 0.5,
        seenByModel: true,
      },
    ]);
    TestBed.configureTestingModule({
      providers: [
        {
          provide: AttachmentStore,
          useValue: { chips: () => chips, remove: vi.fn(), retry: vi.fn(), restore: vi.fn() },
        },
        { provide: STATUS_PORT, useValue: { visionAvailable: signal(true) } },
      ],
    });
    const fixture = TestBed.createComponent(AttachmentTray);
    fixture.componentRef.setInput('composerKey', 'new');
    fixture.detectChanges();
    expect((fixture.nativeElement as HTMLElement).textContent).toContain('chart.png');
  });
});
