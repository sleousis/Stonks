import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { nextRequest } from '../../testing/http';
import { AccountService } from './account.service';
import { AuthService } from './auth.service';
import { provideApi } from './provide-api';
import { UsersService } from './users.service';

describe('Open sign-up API (docs/design/open-signup.md, 8.5)', () => {
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  describe('AuthService, public routes', () => {
    it('reads the sign-up config without a session', async () => {
      const auth = TestBed.inject(AuthService);
      const config = auth.signupConfig();
      const req = await nextRequest(controller, '/api/auth/signup');
      req.flush({
        mode: 'open',
        email_available: true,
        captcha: { provider: 'none', site_key: null },
        versions: { terms: 1, privacy: 1, risk: 1 },
        password: { min: 12, max: 256 },
      });
      expect((await config).mode).toBe('open');
    });

    it('creates an account with the honeypot and both acceptances', async () => {
      const auth = TestBed.inject(AuthService);
      const answer = auth.signUp({
        email: 'ana@example.com',
        display_name: 'Ana',
        password: 'a long sentence here',
        accept_terms: true,
        accept_risk: true,
        website: '',
        captcha_token: null,
      });
      const req = await nextRequest(controller, '/api/auth/signup', 'POST');
      expect(req.request.body).toMatchObject({ email: 'ana@example.com', accept_risk: true });
      req.flush({ status: 'check_email' }, { status: 202, statusText: 'Accepted' });
      expect((await answer).status).toBe('check_email');
    });

    it('spends a link token by POST, never in the URL', async () => {
      const auth = TestBed.inject(AuthService);
      const answer = auth.confirmEmail('tok123');
      const req = await nextRequest(controller, '/api/auth/signup/verify', 'POST');
      expect(req.request.url).not.toContain('tok123');
      expect(req.request.body).toEqual({ token: 'tok123' });
      req.flush({ status: 'verified' });
      expect((await answer).status).toBe('verified');
    });

    it('asks for a new link, a reset link, and sets a new password', async () => {
      const auth = TestBed.inject(AuthService);
      const resend = auth.resend('ana@example.com');
      (await nextRequest(controller, '/api/auth/signup/resend', 'POST')).flush(null, {
        status: 202,
        statusText: 'Accepted',
      });
      await resend;

      const forgot = auth.forgotPassword('ana@example.com');
      const f = await nextRequest(controller, '/api/auth/password/forgot', 'POST');
      expect(f.request.body).toEqual({ email: 'ana@example.com' });
      f.flush(null, { status: 202, statusText: 'Accepted' });
      await forgot;

      const reset = auth.resetPassword('tok', 'new long password');
      const r = await nextRequest(controller, '/api/auth/password/reset', 'POST');
      expect(r.request.body).toEqual({ token: 'tok', password: 'new long password' });
      r.flush(null, { status: 204, statusText: 'No Content' });
      await reset;
    });

    it('keeps the minutes left from Retry-After on a rate limit', async () => {
      const auth = TestBed.inject(AuthService);
      const answer = auth.resend('ana@example.com').catch((e: unknown) => e);
      (await nextRequest(controller, '/api/auth/signup/resend', 'POST')).flush(
        { title: 'Too Many Requests', status: 429, detail: 'rate_limited: slow down' },
        { status: 429, statusText: 'Too Many Requests', headers: { 'Retry-After': '600' } },
      );
      const err = (await answer) as { status: number; problem: Record<string, unknown> };
      expect(err.status).toBe(429);
      expect(err.problem['retry_after']).toBe(600);
    });

    it('reads a legal text', async () => {
      const auth = TestBed.inject(AuthService);
      const text = auth.legal('risk');
      (await nextRequest(controller, '/api/auth/legal/risk')).flush({
        kind: 'risk',
        version: 1,
        title: 'Risk notice',
        text: '# Risk',
      });
      expect((await text).version).toBe(1);
    });

    it('reads and accepts the consents that are due', async () => {
      const auth = TestBed.inject(AuthService);
      const due = auth.consents();
      (await nextRequest(controller, '/api/auth/consents')).flush([
        { kind: 'terms', version: 2, due: true, accepted_at: null, accepted_version: null },
      ]);
      expect((await due)[0].due).toBe(true);

      const accept = auth.acceptConsents(['terms']);
      const req = await nextRequest(controller, '/api/auth/consents', 'POST');
      expect(req.request.body).toEqual({ kinds: ['terms'] });
      req.flush([]);
      await accept;
    });
  });

  describe('AccountService', () => {
    it('reads quotas, starts and lists exports, and deletes the account', async () => {
      const account = TestBed.inject(AccountService);
      const quotas = account.quotas();
      (await nextRequest(controller, '/api/account/quotas')).flush([
        { kind: 'lab_jobs_per_day', used: 3, limit: 20, resets_at: null },
      ]);
      expect((await quotas)[0].used).toBe(3);

      const start = account.startExport();
      (await nextRequest(controller, '/api/account/exports', 'POST')).flush({
        id: 'ex1',
        job_id: 'j1',
        status: 'queued',
        created_at: '2026-12-06T10:00:00Z',
        expires_at: null,
        downloaded_at: null,
      });
      expect((await start).id).toBe('ex1');

      const list = account.exports();
      (await nextRequest(controller, '/api/account/exports')).flush({
        items: [],
        total: 0,
        limit: 500,
        offset: 0,
      });
      expect(await list).toEqual([]);

      expect(account.downloadUrl('ex1')).toBe('/api/account/exports/ex1/download');

      const check = account.deletionCheck();
      (await nextRequest(controller, '/api/account/deletion')).flush({
        last_admin: false,
        portfolios: [],
        stays_at_broker: [],
        grace_days: 7,
      });
      expect((await check).last_admin).toBe(false);

      const gone = account.deleteAccount('my password');
      const del = await nextRequest(controller, '/api/account', 'DELETE');
      expect(del.request.body).toEqual({ confirm: 'DELETE', password: 'my password' });
      del.flush(null, { status: 204, statusText: 'No Content' });
      await gone;
    });
  });

  describe('UsersService, new sign-ups', () => {
    it('lists self-service accounts, approves and deletes', async () => {
      const users = TestBed.inject(UsersService);
      const list = users.signups();
      const req = await nextRequest(controller, '/api/auth/users');
      expect(req.request.urlWithParams).toContain('origin=self');
      req.flush({ items: [], total: 0, limit: 500, offset: 0 });
      expect(await list).toEqual([]);

      const count = users.pendingCount();
      (await nextRequest(controller, '/api/auth/signups/pending')).flush({ count: 2 });
      expect(await count).toBe(2);

      const approve = users.approve('u1');
      (await nextRequest(controller, '/api/auth/users/u1/approve', 'POST')).flush({ id: 'u1' });
      await approve;

      const remove = users.remove('u1', 'asked by email');
      const del = await nextRequest(controller, '/api/auth/users/u1', 'DELETE');
      expect(del.request.urlWithParams).toContain('reason=asked');
      del.flush(null, {
        status: 204,
        statusText: 'No Content',
      });
      await remove;
    });
  });
});
