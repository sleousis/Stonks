import { HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { firstValueFrom } from 'rxjs';

import { provideApi } from '../../api/provide-api';
import { ADMIN, FORBIDDEN, TRADER, UNAUTHORIZED, problem } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { FormKeeperService } from '../forms/form-keeper.service';
import { ToastService } from '../notify/toast.service';
import { NO_ACCESS_PATH, adminGuard } from './auth.guards';
import { AuthTokenService } from './auth-token.service';
import { HARD_NAVIGATE } from './hard-navigate';
import { SessionService } from './session.service';
import { StepUpService } from './step-up.service';

describe('sessionInterceptor', () => {
  let http: HttpClient;
  let controller: HttpTestingController;
  let session: SessionService;
  let router: Router;

  beforeEach(() => {
    sessionStorage.clear();
    document.cookie = 'stonks_csrf=; Max-Age=0; path=/';
    TestBed.configureTestingModule({
      // provideApi() registers [authInterceptor, errorInterceptor, sessionInterceptor].
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: HARD_NAVIGATE, useValue: vi.fn() },
      ],
    });
    http = TestBed.inject(HttpClient);
    controller = TestBed.inject(HttpTestingController);
    session = TestBed.inject(SessionService);
    router = TestBed.inject(Router);
  });

  afterEach(() => controller.verify());

  async function signIn(): Promise<void> {
    const loading = session.load();
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    await loading;
  }

  it('drops every other call while the person signs out, so none comes back 401', async () => {
    await signIn();
    const navigate = vi.spyOn(router, 'navigate').mockResolvedValue(true);
    const answers: string[] = [];
    const ask = (url: string) =>
      http.get(url).subscribe({
        next: () => answers.push(`${url} answered`),
        error: () => answers.push(`${url} failed`),
        complete: () => answers.push(`${url} done`),
      });
    ask('/api/pnl');
    controller.expectOne('/api/pnl').flush({});
    expect(answers).toEqual(['/api/pnl answered', '/api/pnl done']);

    ask('/api/notifications');
    const late = controller.expectOne('/api/notifications');
    const out = session.logout();
    expect(late.cancelled).toBe(true);
    ask('/api/portfolio');
    controller.expectNone('/api/portfolio');
    (await nextRequest(controller, '/api/auth/logout', 'POST')).flush(null, {
      status: 204,
      statusText: 'No Content',
    });
    await out;
    expect(answers).toHaveLength(2);
    expect(navigate).not.toHaveBeenCalled();
  });

  describe('CSRF', () => {
    it('adds X-CSRF-Token to unsafe API requests made with the session', () => {
      document.cookie = 'stonks_csrf=abc; path=/';
      http.post('/api/notifications/read', {}).subscribe();
      const req = controller.expectOne('/api/notifications/read');
      expect(req.request.headers.get('X-CSRF-Token')).toBe('abc');
      req.flush({});
    });

    it('leaves reads alone', () => {
      document.cookie = 'stonks_csrf=abc; path=/';
      http.get('/api/portfolio').subscribe();
      const req = controller.expectOne('/api/portfolio');
      expect(req.request.headers.has('X-CSRF-Token')).toBe(false);
      req.flush({});
    });

    it('skips it when an API token is sent instead', () => {
      document.cookie = 'stonks_csrf=abc; path=/';
      TestBed.inject(AuthTokenService).setToken('stk_x');
      http.post('/api/ticks', {}).subscribe();
      const req = controller.expectOne('/api/ticks');
      expect(req.request.headers.has('X-CSRF-Token')).toBe(false);
      req.flush({});
    });

    it('never sends it to another origin', () => {
      document.cookie = 'stonks_csrf=abc; path=/';
      http.post('https://example.com/api/x', {}).subscribe();
      const req = controller.expectOne('https://example.com/api/x');
      expect(req.request.headers.has('X-CSRF-Token')).toBe(false);
      req.flush({});
    });
  });

  describe('401', () => {
    it('sends a pending session to the code screen on mfa_required', async () => {
      const nav = vi.spyOn(router, 'navigate').mockResolvedValue(true);
      const result = firstValueFrom(http.get('/api/portfolio'));
      controller
        .expectOne('/api/portfolio')
        .flush(problem(401, 'mfa_required: finish signing in'), UNAUTHORIZED);
      await expect(result).rejects.toBeTruthy();
      expect(session.status()).toBe('mfa-pending');
      expect(nav).toHaveBeenCalledWith(['/login'], {
        queryParams: { step: 'code', next: '/' },
      });
    });

    it('sends an expired session to sign-in', async () => {
      await signIn();
      const nav = vi.spyOn(router, 'navigate').mockResolvedValue(true);
      const result = firstValueFrom(http.get('/api/portfolio'));
      controller.expectOne('/api/portfolio').flush(problem(401, 'not_authenticated'), UNAUTHORIZED);
      await expect(result).rejects.toBeTruthy();
      expect(session.status()).toBe('signed-out');
      expect(nav).toHaveBeenCalledWith(['/login'], { queryParams: { next: '/' } });
    });

    it('puts a half-filled form aside before it leaves the page (REQ-ACCT-SESS-13)', async () => {
      await signIn();
      vi.spyOn(router, 'navigate').mockResolvedValue(true);
      let who: string | undefined;
      const keep = vi
        .spyOn(TestBed.inject(FormKeeperService), 'keep')
        .mockImplementation(() => void (who = session.me()?.user_id));
      const result = firstValueFrom(http.post('/api/orders', {}));
      controller.expectOne('/api/orders').flush(problem(401, 'not_authenticated'), UNAUTHORIZED);
      await expect(result).rejects.toBeTruthy();
      expect(keep).toHaveBeenCalledOnce();
      // While the person is still known: the text is theirs alone.
      expect(who).toBe(TRADER.user_id);
    });

    it('stays put in open-reads mode (dev) and leaves the toast to the error interceptor', async () => {
      const nav = vi.spyOn(router, 'navigate');
      const result = firstValueFrom(http.post('/api/ticks', {}));
      controller.expectOne('/api/ticks').flush(problem(401, 'not_authenticated'), UNAUTHORIZED);
      await expect(result).rejects.toBeTruthy();
      expect(nav).not.toHaveBeenCalled();
    });

    it('keeps the second-factor step a 401 names (UX-70)', async () => {
      vi.spyOn(router, 'navigate').mockResolvedValue(true);
      const result = firstValueFrom(http.get('/api/portfolio'));
      controller
        .expectOne('/api/portfolio')
        .flush({ ...problem(401, 'mfa_required: x'), next_step: 'verify' }, UNAUTHORIZED);
      await expect(result).rejects.toBeTruthy();
      expect(session.step()).toBe('verify');
    });

    it('bearer 401 clears the tab token and navigates to /login (UX-39)', async () => {
      const tokens = TestBed.inject(AuthTokenService);
      tokens.setToken('stk_revoked');
      const nav = vi.spyOn(router, 'navigate').mockResolvedValue(true);
      const result = firstValueFrom(http.get('/api/portfolio'));
      controller.expectOne('/api/portfolio').flush(problem(401, 'not_authenticated'), UNAUTHORIZED);
      await expect(result).rejects.toBeTruthy();
      expect(tokens.token()).toBeNull();
      expect(sessionStorage.getItem('stonks.apiToken')).toBeNull();
      expect(session.status()).toBe('signed-out');
      expect(nav).toHaveBeenCalledWith(['/login'], { queryParams: { next: '/' } });
    });

    it('lets the sign-in routes handle their own failures', async () => {
      await signIn();
      const nav = vi.spyOn(router, 'navigate');
      const result = firstValueFrom(http.post('/api/auth/mfa/verify', {}));
      controller
        .expectOne('/api/auth/mfa/verify')
        .flush(problem(401, 'invalid_credentials'), UNAUTHORIZED);
      await expect(result).rejects.toBeTruthy();
      expect(nav).not.toHaveBeenCalled();
      expect(session.status()).toBe('signed-in');
    });
  });

  describe('step-up', () => {
    it('asks for a code on step_up_required, then retries once', async () => {
      await signIn();
      const stepUp = TestBed.inject(StepUpService);
      const error = vi.spyOn(TestBed.inject(ToastService), 'error');
      const result = firstValueFrom(http.post('/api/auth/password', { a: 1 }));
      controller
        .expectOne('/api/auth/password')
        .flush(problem(403, 'step_up_required: password.change needs a fresh factor'), FORBIDDEN);
      await tick();
      expect(stepUp.request()).not.toBeNull();

      const submitted = stepUp.submit({ code: '123456' });
      (await nextRequest(controller, '/api/auth/mfa/verify', 'POST')).flush({
        method: 'totp',
        csrf_token: null,
        recovery_codes_left: 10,
      });
      await submitted;

      const retry = await nextRequest(controller, '/api/auth/password', 'POST');
      expect(retry.request.body).toEqual({ a: 1 });
      retry.flush(null, { status: 204, statusText: 'No Content' });
      await expect(result).resolves.toBeNull();
      expect(error).not.toHaveBeenCalled();
    });

    it('fails with the original error when the prompt is cancelled', async () => {
      await signIn();
      const stepUp = TestBed.inject(StepUpService);
      const error = vi.spyOn(TestBed.inject(ToastService), 'error');
      const result = firstValueFrom(http.post('/api/auth/password', {}));
      controller
        .expectOne('/api/auth/password')
        .flush(problem(403, 'step_up_required: x'), FORBIDDEN);
      await tick();
      stepUp.cancel();
      await expect(result).rejects.toMatchObject({ status: 403 });
      // The trader cancelled: no error toast on top (UX-38).
      expect(error).not.toHaveBeenCalled();
    });
  });

  describe('consent_required (open sign-up, 5.8)', () => {
    it('sends the person to the consent step and back to this page, without a toast', async () => {
      await signIn();
      const toasts = TestBed.inject(ToastService);
      const toast = vi.spyOn(toasts, 'error');
      const nav = vi.spyOn(router, 'navigate').mockResolvedValue(true);
      const done = firstValueFrom(http.post('/api/portfolios', {})).catch((e: unknown) => e);
      (await nextRequest(controller, '/api/portfolios', 'POST')).flush(
        { ...problem(403, 'consent_required: accept the new terms'), code: 'consent_required' },
        FORBIDDEN,
      );
      await done;
      await tick();
      expect(nav).toHaveBeenCalledWith(['/login'], {
        queryParams: { step: 'consent', next: router.url },
      });
      expect(session.consentDue()).toBeNull();
      expect(toast).not.toHaveBeenCalled();
    });

    it('sends a first password to the new password step, reads included', async () => {
      await signIn();
      const toast = vi.spyOn(TestBed.inject(ToastService), 'error');
      const nav = vi.spyOn(router, 'navigate').mockResolvedValue(true);
      const done = firstValueFrom(http.get('/api/portfolios')).catch((e: unknown) => e);
      (await nextRequest(controller, '/api/portfolios')).flush(
        { ...problem(403, 'choose your own password'), code: 'password_change_required' },
        FORBIDDEN,
      );
      await done;
      expect(nav).toHaveBeenCalledWith(['/login'], {
        queryParams: { step: 'new-password', next: router.url },
      });
      expect(session.passwordChangeDue()).toBe(true);
      expect(session.canRead()).toBe(false);
      expect(toast).not.toHaveBeenCalled();
    });

    it('leaves the public sign-up routes to their pages', async () => {
      const nav = vi.spyOn(router, 'navigate').mockResolvedValue(true);
      const done = firstValueFrom(http.post('/api/auth/signup', {})).catch((e: unknown) => e);
      (await nextRequest(controller, '/api/auth/signup', 'POST')).flush(
        problem(401, 'not_authenticated: x'),
        UNAUTHORIZED,
      );
      await done;
      expect(nav).not.toHaveBeenCalled();
    });
  });
  describe('a role taken away while signed in (REQ-UX-ROLE-9)', () => {
    const DENIED = {
      ...problem(403, 'audit.read is not allowed for this principal'),
      code: 'forbidden',
    };

    async function signInAsAdmin(): Promise<void> {
      const loading = session.load();
      (await nextRequest(controller, '/api/auth/me')).flush(ADMIN);
      await loading;
    }

    it('asks who we are again and says so once, however many calls fail', async () => {
      await signInAsAdmin();
      const toast = vi.spyOn(TestBed.inject(ToastService), 'error');
      const first = firstValueFrom(http.get('/api/audit')).catch((e: unknown) => e);
      const second = firstValueFrom(http.get('/api/audit/facets')).catch((e: unknown) => e);
      (await nextRequest(controller, '/api/audit')).flush(DENIED, FORBIDDEN);
      (await nextRequest(controller, '/api/audit/facets')).flush(DENIED, FORBIDDEN);
      await first;
      await second;
      (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
      await tick();
      expect(session.isAdmin()).toBe(false);
      expect(toast).toHaveBeenCalledTimes(1);
      expect(toast.mock.calls[0][1]).toBe('You do not have access to this');
    });

    it('leaves an admin page for the No access page once the role is gone', async () => {
      router.resetConfig([
        { path: 'admin/audit', canActivate: [adminGuard], children: [] },
        { path: 'no-access', children: [] },
      ]);
      await signInAsAdmin();
      await router.navigateByUrl('/admin/audit');
      const nav = vi.spyOn(router, 'navigateByUrl');
      const done = firstValueFrom(http.get('/api/audit')).catch((e: unknown) => e);
      (await nextRequest(controller, '/api/audit')).flush(DENIED, FORBIDDEN);
      await done;
      (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
      await tick();
      expect(nav).toHaveBeenCalledWith(NO_ACCESS_PATH, { skipLocationChange: true });
    });

    it('stays put when the role did not change', async () => {
      await signIn();
      const nav = vi.spyOn(router, 'navigateByUrl');
      const done = firstValueFrom(http.get('/api/audit')).catch((e: unknown) => e);
      (await nextRequest(controller, '/api/audit')).flush(DENIED, FORBIDDEN);
      await done;
      (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
      await tick();
      expect(nav).not.toHaveBeenCalled();
    });
  });
});
