import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { HARD_NAVIGATE } from '../../core/auth/hard-navigate';
import { SessionService } from '../../core/auth/session.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../testing/http';
import { YourData, quotaText } from './your-data';

describe('YourData (open sign-up 5.11, REQ-ACCT-SIGNUP-24/25/27)', () => {
  let fixture: ComponentFixture<YourData>;
  let controller: HttpTestingController;
  let hardNavigate: ReturnType<typeof vi.fn>;

  beforeEach(async () => {
    hardNavigate = vi.fn();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: HARD_NAVIGATE, useValue: hardNavigate },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(controller, '/api/auth/me')).flush({ ...TRADER, role: 'viewer' });
    await loading;
  });

  afterEach(() => controller.verify());

  async function render(exports: object[] = []) {
    fixture = TestBed.createComponent(YourData);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/account/quotas')).flush([
      { kind: 'lab_jobs_per_day', used: 3, limit: 20, resets_at: null },
      { kind: 'data_exports_per_day', used: 0, limit: 1, resets_at: null },
      { kind: 'price_alerts_active', used: 2, limit: null, resets_at: null },
    ]);
    (await nextRequest(controller, '/api/account/exports')).flush(page(exports));
    await settle();
    return fixture.nativeElement as HTMLElement;
  }

  async function settle() {
    await tick();
    fixture.detectChanges();
  }

  function button(el: HTMLElement | Document, text: string) {
    return [...el.querySelectorAll('button')].find((b) => b.textContent?.trim().startsWith(text))!;
  }

  it('reads quota use against limits', async () => {
    const el = await render();
    expect(el.textContent).toContain('Lab runs today');
    expect(el.textContent).toContain('3 of 20');
    expect(el.textContent).toContain('2, no limit');
    expect(quotaText({ used: 0, limit: 0 })).toBe('Not allowed');
  });

  it('starts an export and offers the download when it is ready', async () => {
    const el = await render();
    button(el, 'Download my data').click();
    (await nextRequest(controller, '/api/account/exports', 'POST')).flush({
      id: 'ex1',
      job_id: 'j1',
      status: 'queued',
      created_at: '2026-12-06T10:00:00Z',
      expires_at: null,
      downloaded_at: null,
    });
    await tick();
    (await nextRequest(controller, '/api/account/exports')).flush(
      page([
        {
          id: 'ex1',
          job_id: 'j1',
          status: 'ready',
          created_at: '2026-12-06T10:00:00Z',
          expires_at: '2099-12-13T10:00:00Z',
          downloaded_at: null,
          error: null,
        },
      ]),
    );
    (await nextRequest(controller, '/api/account/quotas')).flush([
      { kind: 'data_exports_per_day', used: 1, limit: 1, resets_at: '2026-12-07T00:00:00Z' },
    ]);
    await settle();
    const link = el.querySelector<HTMLAnchorElement>('a[download]')!;
    expect(link.getAttribute('href')).toBe('/api/account/exports/ex1/download');
    expect(el.textContent).toContain('One export per day. Next at');
    expect(button(el, 'Make a new file').disabled).toBe(true);
    fixture.destroy();
  });

  it('waits 24 hours after the last export, over midnight too', async () => {
    const at = new Date(Date.now() - 23 * 3600 * 1000).toISOString();
    const el = await render([
      {
        id: 'ex2',
        job_id: 'j2',
        status: 'ready',
        created_at: at,
        expires_at: new Date(Date.now() + 3600 * 1000).toISOString(),
        downloaded_at: null,
      },
    ]);
    expect(el.textContent).toContain('One export per day. Next at');
    expect(button(el, 'Make a new file').disabled).toBe(true);
  });

  it('says an old file expired', async () => {
    const el = await render([
      {
        id: 'ex0',
        job_id: 'j0',
        status: 'expired',
        created_at: '2026-11-01T10:00:00Z',
        expires_at: '2026-11-08T10:00:00Z',
        downloaded_at: null,
      },
    ]);
    expect(el.textContent).toContain('Expired, request again.');
  });

  it('deletes only after the typed phrase, then leaves for the landing page', async () => {
    const el = await render();
    button(el, 'Delete my account').click();
    (await nextRequest(controller, '/api/account/deletion')).flush({
      last_admin: false,
      portfolios: [],
      stays_at_broker: [{ portfolio: 'IBKR', symbol: 'AAPL.US', quantity: 4 }],
      grace_days: 7,
    });
    await settle();
    expect(document.body.textContent).toContain('Delete your account?');
    expect(document.body.textContent).toContain('Sign in within 7 days to keep your account.');
    expect(document.body.textContent).toContain('These stay at your broker account');
    expect(document.querySelector('.staying li')!.textContent).toContain('AAPL.US');
    const del = button(document, 'Delete account');
    expect(del.disabled).toBe(true);
    const phrase = document.querySelector<HTMLInputElement>('#delete-phrase')!;
    phrase.value = 'delete';
    phrase.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(del.disabled).toBe(true);
    phrase.value = 'DELETE';
    phrase.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(del.disabled).toBe(true);
    const password = document.querySelector<HTMLInputElement>('#delete-password')!;
    password.value = 'my password';
    password.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(del.disabled).toBe(false);
    del.click();
    const req = await nextRequest(controller, '/api/account', 'DELETE');
    expect(req.request.body).toEqual({ confirm: 'DELETE', password: 'my password' });
    req.flush(null, { status: 204, statusText: 'No Content' });
    await settle();
    expect(hardNavigate).toHaveBeenCalledWith('/landing?deleted=1');
  });

  it('names what blocks deletion and keeps the button off (D21, D22)', async () => {
    const el = await render();
    button(el, 'Delete my account').click();
    (await nextRequest(controller, '/api/account/deletion')).flush({
      last_admin: false,
      portfolios: [{ id: 'pf1', name: 'Main', stage: 'live_small' }],
      stays_at_broker: [],
      grace_days: 7,
    });
    await settle();
    const phrase = document.querySelector<HTMLInputElement>('#delete-phrase')!;
    phrase.value = 'DELETE';
    phrase.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(document.body.textContent).toContain(
      'Close your live portfolio first: Main is at the live small stage.',
    );
    expect(button(document, 'Delete account').disabled).toBe(true);
    expect(hardNavigate).not.toHaveBeenCalled();
  });
});
