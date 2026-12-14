import { provideHttpClientTesting, HttpTestingController } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, tick } from '../../../testing/http';
import { JournalScreenshots, MAX_SHOT_BYTES, isPngOrJpeg } from './journal-screenshots';

const PNG = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2];

describe('JournalScreenshots (REQ-BOOKS-LIM-4)', () => {
  let fixture: ComponentFixture<JournalScreenshots>;
  let http: HttpTestingController;
  let error: ReturnType<typeof vi.fn>;
  let success: ReturnType<typeof vi.fn>;

  beforeEach(async () => {
    error = vi.fn();
    success = vi.fn();
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: PortfolioContextService,
          useValue: { selectedId: () => 'pf_1', query: () => ({ portfolio_id: 'pf_1' }) },
        },
        {
          provide: SessionService,
          useValue: { can: () => true, whyNot: () => null, csrfToken: () => null },
        },
        { provide: ToastService, useValue: { error, success } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(JournalScreenshots);
    fixture.componentRef.setInput('tradeId', 7);
    fixture.detectChanges();
    // REQ-BOOKS-ST-1: the section holds its place while it loads.
    expect(fixture.nativeElement.querySelector('app-loading-state')).not.toBeNull();
    (await nextRequest(http, '/api/journal/trades/7/images')).flush([]);
    await tick(5);
    fixture.detectChanges();
  });

  function said(): string | undefined {
    fixture.detectChanges();
    return fixture.nativeElement.querySelector('app-write-error [role=alert]')?.textContent;
  }

  async function pick(file: File): Promise<void> {
    const input = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
      'input[type=file]',
    )!;
    expect(input.accept).toBe('image/png,image/jpeg');
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new Event('change'));
    await tick(5);
  }

  it('never sends a file over 5 MB', async () => {
    const big = new File([new Uint8Array(PNG), new Uint8Array(MAX_SHOT_BYTES)], 'big.png', {
      type: 'image/png',
    });
    await pick(big);
    expect(said()).toBe('A screenshot is at most 5 MB.');
    http.expectNone({ method: 'POST' });
  });

  it('never sends a file that only claims to be a PNG', async () => {
    await pick(new File(['<svg/>'], 'fake.png', { type: 'image/png' }));
    expect(said()).toBe('Pick a PNG or JPEG image.');
    http.expectNone({ method: 'POST' });
  });

  it('sends a real PNG', async () => {
    await pick(new File([new Uint8Array(PNG)], 'chart.png', { type: 'image/png' }));
    const req = await nextRequest(http, '/api/journal/trades/7/images', 'POST');
    expect(req.request.body).toEqual({ data: btoa(String.fromCharCode(...PNG)) });
    req.flush(
      { title: 'x', status: 422, detail: 'A trade holds at most 3 screenshots.' },
      { status: 422, statusText: 'Unprocessable' },
    );
    await tick(5);
    // REQ-BOOKS-ST-5: the reason shows beside the button, once.
    expect(said()).toBe('A trade holds at most 3 screenshots. Check the form and try again.');
    expect(error).not.toHaveBeenCalled();
    expect(success).not.toHaveBeenCalled();
  });

  it('knows PNG and JPEG by their first bytes', async () => {
    expect(await isPngOrJpeg(new Blob([new Uint8Array([0xff, 0xd8, 0xff, 0xe0])]))).toBe(true);
    expect(await isPngOrJpeg(new Blob(['RIFF0000WEBP']))).toBe(false);
  });
});
