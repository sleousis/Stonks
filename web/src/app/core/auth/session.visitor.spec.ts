import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { AuthService } from '../../api/auth.service';
import { provideApi } from '../../api/provide-api';
import { TRADER, UNAUTHORIZED } from '../../../testing/auth-fixtures';
import { nextRequest } from '../../../testing/http';
import { AuthTokenService } from './auth-token.service';
import { HARD_NAVIGATE } from './hard-navigate';
import { SessionService } from './session.service';

/**
 * A browser with no CSRF cookie and no API token has nobody to ask about:
 * asking `/api/auth/me` anyway put a failed request (401) in every visitor's
 * browser log.
 */
describe('SessionService for a visitor', () => {
  let session: SessionService;
  let controller: HttpTestingController;

  const config = (reads_open: boolean) => ({ mode: 'open', reads_open });

  beforeEach(() => {
    sessionStorage.clear();
    document.cookie = 'stonks_csrf=; Max-Age=0; path=/';
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: HARD_NAVIGATE, useValue: vi.fn() },
      ],
    });
    session = TestBed.inject(SessionService);
    controller = TestBed.inject(HttpTestingController);
  });

  // Fails on any request a test did not answer, /api/auth/me too.
  afterEach(() => controller.verify());

  it('is signed out without asking who it is', async () => {
    const loading = session.load();
    (await nextRequest(controller, '/api/auth/signup')).flush(config(false));
    expect(await loading).toBe('signed-out');
    expect(session.canRead()).toBe(false);
  });

  it('opens where reads need no sign-in (an install without accounts)', async () => {
    const loading = session.load();
    (await nextRequest(controller, '/api/auth/signup')).flush(config(true));
    expect(await loading).toBe('open');
    expect(session.canRead()).toBe(true);
  });

  it('is unreachable, not signed out, when Stonks does not answer', async () => {
    const loading = session.load();
    (await nextRequest(controller, '/api/auth/signup')).error(new ProgressEvent('error'));
    expect(await loading).toBe('unreachable');
  });

  it('asks again after no answer, so a start without a connection recovers', async () => {
    for (let i = 0; i < 2; i++) {
      const loading = session.load(true);
      (await nextRequest(controller, '/api/auth/signup')).error(new ProgressEvent('error'));
      expect(await loading).toBe('unreachable');
    }
    // A page reads the settings itself too, not the failure from before.
    const page = TestBed.inject(AuthService).signupConfig();
    (await nextRequest(controller, '/api/auth/signup')).flush(config(false));
    expect((await page).mode).toBe('open');
    const back = session.load(true);
    (await nextRequest(controller, '/api/auth/signup')).flush(config(false));
    expect(await back).toBe('signed-out');
  });

  it('asks who it is with a saved API token', async () => {
    TestBed.inject(AuthTokenService).setToken('stk_abc');
    const loading = session.load();
    const req = await nextRequest(controller, '/api/auth/me');
    expect(req.request.headers.get('Authorization')).toBe('Bearer stk_abc');
    req.flush({ ...TRADER, via: 'token' });
    expect(await loading).toBe('signed-in');
  });

  it('asks who it is with the cookie of a session, over https or http', async () => {
    let cookies = '';
    vi.spyOn(document, 'cookie', 'get').mockImplementation(() => cookies);
    for (const name of ['__Host-stonks_csrf', 'stonks_csrf']) {
      cookies = `${name}=abc`;
      const loading = session.load(true);
      (await nextRequest(controller, '/api/auth/me')).flush(
        { title: 'x', status: 401 },
        UNAUTHORIZED,
      );
      expect(await loading, name).toBe('signed-out');
    }
    vi.restoreAllMocks();
  });

  it('lets the server say that a signed-in person is gone, never a missing cookie', async () => {
    document.cookie = 'stonks_csrf=abc; path=/';
    const first = session.load();
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    await first;
    document.cookie = 'stonks_csrf=; Max-Age=0; path=/';
    const again = session.load(true);
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    expect(await again).toBe('signed-in');
  });

  it('hands its answer to the first page, once', async () => {
    const loading = session.load();
    (await nextRequest(controller, '/api/auth/signup')).flush(config(false));
    await loading;
    const auth = TestBed.inject(AuthService);
    expect((await auth.signupConfig()).mode).toBe('open');
    const later = auth.signupConfig();
    (await nextRequest(controller, '/api/auth/signup')).flush({ ...config(false), mode: 'closed' });
    expect((await later).mode).toBe('closed');
  });
});
