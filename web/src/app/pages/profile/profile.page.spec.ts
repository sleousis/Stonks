import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { MeView, TokenView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { HARD_NAVIGATE } from '../../core/auth/hard-navigate';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { FORBIDDEN, TRADER, problem } from '../../../testing/auth-fixtures';
import { nextRequest, page, tick } from '../../../testing/http';
import { ProfilePage } from './profile.page';

const TOKEN: TokenView = {
  id: 'tok_1',
  name: 'laptop',
  scopes: ['read'],
  created_at: '2026-09-01T10:00:00Z',
  last_used_at: null,
  expires_at: null,
  revoked_at: null,
};

describe('ProfilePage', () => {
  let fixture: ComponentFixture<ProfilePage>;
  let controller: HttpTestingController;
  let hardNavigate: ReturnType<typeof vi.fn>;

  beforeEach(() => {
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
  });

  afterEach(() => {
    // A sign-out cancels the reads still on their way, so there is nobody to answer.
    const waiting = (match: Parameters<typeof controller.match>[0]) =>
      controller.match(match).filter((req) => !req.cancelled);
    // Your data reads quotas and exports on its own; answered where a test cares.
    for (const req of waiting('/api/account/quotas')) req.flush([]);
    // Signed-in devices reads its own list; tested in profile-sessions.spec.ts.
    for (const req of waiting((r) => r.url.startsWith('/api/auth/sessions'))) {
      req.flush(page([]));
    }
    for (const req of waiting(
      (r) => r.method === 'GET' && r.url.split('?')[0] === '/api/auth/passkeys',
    )) {
      req.flush(page([]));
    }
    // A waiting second factor reset; tested in profile-mfa-recovery.spec.ts.
    for (const req of waiting((r) => r.method === 'GET' && r.url === '/api/auth/mfa/recovery')) {
      req.flush({ due_at: null });
    }
    for (const req of waiting((r) => r.url.startsWith('/api/account/exports'))) {
      req.flush(page([]));
    }
    // Security history reads its own list; tested in profile-security-history.spec.ts.
    for (const req of waiting((r) => r.url.startsWith('/api/audit/me'))) {
      req.flush(page([]));
    }
    controller.verify();
  });

  async function render(me: MeView = TRADER, tokens: TokenView[] = [TOKEN]) {
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(controller, '/api/auth/me')).flush(me);
    await loading;
    fixture = TestBed.createComponent(ProfilePage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/auth/tokens')).flush(page(tokens));
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function type(el: HTMLElement, selector: string, value: string) {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  function button(el: HTMLElement, text: string) {
    return [...el.querySelectorAll('button')].find((b) => b.textContent?.trim().startsWith(text))!;
  }

  /** The password and token forms open from a secondary button (F48). */
  function openForm(el: HTMLElement, text: 'Change password…' | 'New token…'): void {
    button(el, text).click();
    fixture.detectChanges();
  }

  it('leaves the portfolios to the Portfolio workspace (F3)', async () => {
    const el = await render();
    expect(el.querySelector('app-portfolios-panel')).toBeNull();
    const sections = [...el.querySelectorAll('.section-link')].map((a) => a.textContent?.trim());
    expect(sections).not.toContain('Portfolios');
  });

  it('lists passkeys and removes one after asking (REQ-ACCT-MFA-9)', async () => {
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    const el = await render();
    (await nextRequest(controller, '/api/auth/passkeys')).flush(
      page([
        {
          id: 'pk_1',
          name: 'iPhone',
          backed_up: true,
          created_at: '2026-12-01T10:00:00Z',
          last_used_at: null,
        },
      ]),
    );
    await tick();
    fixture.detectChanges();
    const list = el.querySelector('[aria-label="Your passkeys"]')!;
    expect(list.textContent).toContain('iPhone');
    expect(list.textContent).toContain('synced');
    el.querySelector<HTMLButtonElement>('[aria-label="Remove passkey iPhone"]')!.click();
    await tick();
    const removed = await nextRequest(controller, '/api/auth/passkeys/pk_1', 'DELETE');
    removed.flush(null, { status: 204, statusText: 'No Content' });
    await tick();
    (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
    await tick();
  });

  it('flags a token unused for 90 days and shows its last uses (TOK-9, AUTH-20)', async () => {
    const el = await render(TRADER, [{ ...TOKEN, stale: true }]);
    const tokens = el.querySelector('#tokens')!;
    expect(tokens.textContent).toContain('Not used for 90 days');
    const toggle = tokens.querySelector<HTMLButtonElement>('.uses-toggle')!;
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    toggle.click();
    fixture.detectChanges();
    (await nextRequest(controller, '/api/auth/tokens/tok_1/uses')).flush(
      page([
        {
          used_at: '2026-12-01T10:00:00Z',
          ip: '203.0.113.9',
          place: 'Internet',
          route_group: 'portfolio',
        },
      ]),
    );
    await tick();
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    const uses = tokens.querySelector('app-token-uses')!.textContent;
    expect(uses).toContain('203.0.113.9');
    expect(uses).toContain('portfolio');
    toggle.click();
    fixture.detectChanges();
    expect(tokens.querySelector('app-token-uses')).toBeNull();
  });

  it('shows the account and the tokens', async () => {
    const el = await render();
    expect(el.textContent).toContain('ann@example.com');
    expect(el.textContent).toContain('Trader');
    expect(el.textContent).toContain('laptop');
    expect(el.textContent).toContain('never used');
    expect(el.textContent).toContain('For scripts and assistant tools.');
    expect(el.textContent).not.toContain('MCP');
  });

  describe('the token list (REQ-ACCT-UX-11)', () => {
    const section = (el: HTMLElement) => el.querySelector('#tokens')!;

    it('shows a loading state, then an error with a retry that works', async () => {
      const loading = TestBed.inject(SessionService).load();
      (await nextRequest(controller, '/api/auth/me')).flush(TRADER);
      await loading;
      fixture = TestBed.createComponent(ProfilePage);
      fixture.detectChanges();
      const el = fixture.nativeElement as HTMLElement;
      const first = await nextRequest(controller, '/api/auth/tokens');
      expect(section(el).querySelector('app-loading-state')).not.toBeNull();

      first.flush(problem(500, 'boom'), { status: 500, statusText: 'Server Error' });
      await tick();
      fixture.detectChanges();
      const error = section(el).querySelector('app-error-state')!;
      expect(error.textContent).toContain('Could not load your tokens');
      button(error as HTMLElement, 'Try again').click();
      fixture.detectChanges();
      (await nextRequest(controller, '/api/auth/tokens')).flush(page([TOKEN]));
      await tick();
      fixture.detectChanges();
      expect(section(el).textContent).toContain('laptop');
    });

    it('says what to do next when there is none', async () => {
      const el = await render(TRADER, []);
      const empty = section(el).querySelector('app-empty-state')!;
      expect(empty.textContent).toContain('No API tokens');
      expect(empty.textContent).toContain('Create one to use the MCP server');
    });

    it('is never blank when nobody is signed in', () => {
      fixture = TestBed.createComponent(ProfilePage);
      fixture.detectChanges();
      const el = fixture.nativeElement as HTMLElement;
      expect(section(el).querySelector('app-empty-state')?.textContent).toContain(
        'Sign in to see your tokens.',
      );
    });
  });

  it('offers only the token scopes your role may hold', async () => {
    const scopes = (el: HTMLElement) =>
      [...el.querySelectorAll('.scopes strong')].map((i) => i.textContent?.trim());
    const viewer = await render({ ...TRADER, role: 'viewer', scopes: ['read'] });
    openForm(viewer, 'New token…');
    // A viewer may paper trade (open sign-up), never trade for real.
    expect(scopes(viewer)).toEqual(['Read', 'Paper']);
    expect(viewer.querySelector('.more-scopes')).toBeNull();
  });

  it('keeps the forms closed until asked, with one primary each (F48, F109)', async () => {
    const el = await render();
    expect(el.querySelector('#pw-current')).toBeNull();
    expect(el.querySelector('#token-name')).toBeNull();
    expect(el.querySelector('#security .btn-primary')).toBeNull();
    expect(el.querySelector('#tokens .btn-primary')).toBeNull();
    // The account row names the person once; no "Get set up" button in the header.
    expect(el.textContent).not.toContain('Get set up');
    expect(
      [...el.querySelectorAll('.fact-list dt')].map((d) => d.textContent?.trim()),
    ).not.toContain('Email');
    openForm(el, 'Change password…');
    expect(el.querySelector('#pw-current')).not.toBeNull();
    button(el, 'Cancel').click();
    fixture.detectChanges();
    expect(el.querySelector('#pw-current')).toBeNull();
  });

  it('shows Display on Profile, moved from Settings (F24)', async () => {
    const el = await render();
    expect(el.querySelector('#display h2')?.textContent?.trim()).toBe('Display');
    expect(el.querySelector('app-display-prefs')).not.toBeNull();
    expect([...el.querySelectorAll('.section-link')].map((a) => a.textContent?.trim())).toContain(
      'Display',
    );
  });

  it('offers a trader read, paper, trade and lab scopes, lab under More permissions (F44)', async () => {
    const el = await render();
    openForm(el, 'New token…');
    expect(el.querySelector('.more-scopes strong')?.textContent?.trim()).toBe('Lab');
    const values = [...el.querySelectorAll('.scopes strong')].map((i) => i.textContent?.trim());
    expect(values).toEqual(['Read', 'Paper', 'Trade', 'Lab']);
  });

  it('changes your own name and shows it at once (REQ-ACCT-ID-10)', async () => {
    const el = await render();
    expect(el.querySelector('#display-name')).toBeNull();
    button(el, 'Change name…').click();
    fixture.detectChanges();
    const input = el.querySelector<HTMLInputElement>('#display-name')!;
    expect(input.value).toBe(TRADER.display_name);
    type(el, '#display-name', '   ');
    button(el, 'Save name').click();
    fixture.detectChanges();
    expect(el.querySelector('#display-name-error')).not.toBeNull();
    type(el, '#display-name', 'Ann Lee');
    button(el, 'Save name').click();
    const req = await nextRequest(controller, '/api/auth/me', 'PATCH');
    expect(req.request.body).toEqual({ display_name: 'Ann Lee' });
    req.flush({ ...TRADER, display_name: 'Ann Lee' });
    (await nextRequest(controller, '/api/auth/me')).flush({ ...TRADER, display_name: 'Ann Lee' });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('#display-name')).toBeNull();
    expect(el.querySelector('.identity .name')?.textContent).toContain('Ann Lee');
  });

  it('checks the new password before sending', async () => {
    const el = await render();
    openForm(el, 'Change password…');
    type(el, '#pw-current', 'old-password');
    type(el, '#pw-next', 'short');
    type(el, '#pw-repeat', 'other');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
    expect(el.textContent).toContain('Use at least 12 characters.');
    expect(el.textContent).toContain('The two passwords differ.');
    controller.expectNone('/api/auth/password');
    // UX-61: each invalid field points at the error it shows.
    for (const id of ['pw-next', 'pw-repeat']) {
      const input = el.querySelector<HTMLInputElement>('#' + id)!;
      expect(input.getAttribute('aria-invalid'), id).toBe('true');
      const described = el.querySelector('#' + input.getAttribute('aria-describedby'));
      expect(described?.classList.contains('error'), id).toBe(true);
    }
  });

  it('changes the password, asking for a code when the API wants one', async () => {
    const el = await render();
    openForm(el, 'Change password…');
    const stepUp = TestBed.inject(StepUpService);
    type(el, '#pw-current', 'old-password-123');
    type(el, '#pw-next', 'a much longer phrase');
    type(el, '#pw-repeat', 'a much longer phrase');
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));

    (await nextRequest(controller, '/api/auth/password', 'POST')).flush(
      problem(403, 'step_up_required: password.change needs a fresh second factor'),
      FORBIDDEN,
    );
    await vi.waitFor(() => expect(stepUp.request()).not.toBeNull());
    const submitted = stepUp.submit({ code: '123456' });
    (await nextRequest(controller, '/api/auth/mfa/verify', 'POST')).flush({
      method: 'totp',
      csrf_token: null,
      recovery_codes_left: 10,
    });
    await submitted;
    const retry = await nextRequest(controller, '/api/auth/password', 'POST');
    expect(retry.request.body).toEqual({
      current_password: 'old-password-123',
      new_password: 'a much longer phrase',
    });
    retry.flush(null, { status: 204, statusText: 'No Content' });
    (await nextRequest(controller, '/api/auth/tokens')).flush(page([]));
    (await nextRequest(controller, '/api/telegram/link')).flush({
      configured: true,
      linked: false,
    });
    await tick();
  });

  describe('after a password change (REQ-ACCT-AUTH-11)', () => {
    async function change(tokens: TokenView[], linked: boolean) {
      const el = await render();
      openForm(el, 'Change password…');
      type(el, '#pw-current', 'old-password-123');
      type(el, '#pw-next', 'a much longer phrase');
      type(el, '#pw-repeat', 'a much longer phrase');
      el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
      (await nextRequest(controller, '/api/auth/password', 'POST')).flush(null, {
        status: 204,
        statusText: 'No Content',
      });
      (await nextRequest(controller, '/api/auth/tokens')).flush(page(tokens));
      (await nextRequest(controller, '/api/telegram/link')).flush({ configured: true, linked });
      await tick();
    }

    it('offers to end API tokens and Telegram, and ends both', async () => {
      const ask = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
      await change([TOKEN], true);
      expect(ask.mock.calls[0][0].points).toHaveLength(2);
      const end = await nextRequest(controller, '/api/auth/access/end', 'POST');
      expect(end.request.body).toEqual({ api_tokens: true, telegram: true });
      end.flush({ api_tokens: 1, telegram: true });
      await tick();
      (await nextRequest(controller, '/api/auth/tokens')).flush(page([]));
    });

    it('keeps them when the person says so', async () => {
      const ask = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(false);
      await change([TOKEN], false);
      expect(ask.mock.calls[0][0].points).toHaveLength(1);
      controller.expectNone('/api/auth/access/end');
    });

    it('asks nothing when there is nothing left to end', async () => {
      const ask = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
      await change(
        [
          { ...TOKEN, revoked_at: '2026-09-02T10:00:00Z' },
          { ...TOKEN, expires_at: '2020-01-01T00:00:00Z' },
        ],
        false,
      );
      expect(ask).not.toHaveBeenCalled();
    });
  });

  it('makes new recovery codes and shows them once', async () => {
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    const el = await render();
    button(el, 'Make new codes').click();
    (await nextRequest(controller, '/api/auth/recovery-codes', 'POST')).flush({
      recovery_codes: ['aaaa-1111', 'bbbb-2222'],
    });
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('aaaa-1111');
    expect(el.textContent).toContain('You cannot see these again.');
  });

  it('creates a token and shows it once', async () => {
    const el = await render();
    openForm(el, 'New token…');
    type(el, '#token-name', 'ci');
    el.querySelector('#token-name')!.closest('form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(controller, '/api/auth/tokens', 'POST');
    expect(req.request.body).toEqual({
      name: 'ci',
      scopes: ['read'],
      expires_in_days: 365,
      toolsets: null,
    });
    req.flush({ token: 'stk_new_secret', info: { ...TOKEN, id: 'tok_2', name: 'ci' } });
    (await nextRequest(controller, '/api/auth/tokens')).flush(page([TOKEN]));
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.single')?.textContent).toBe('stk_new_secret');
    // Off screen above the form otherwise: Copy takes the focus (AO-12).
    await tick();
    expect(document.activeElement?.textContent?.trim()).toBe('Copy');
  });

  it('limits a token to the MCP tool groups you pick', async () => {
    const el = await render();
    openForm(el, 'New token…');
    type(el, '#token-name', 'mcp');
    const details = el.querySelector('details.toolsets') as HTMLDetailsElement;
    details.open = true;
    details.dispatchEvent(new Event('toggle'));
    (await nextRequest(controller, '/api/auth/toolsets')).flush(
      page([
        { name: 'risk', about: 'Risk: Read the current risk of your portfolios.' },
        { name: 'decisions', about: 'Trade decisions: Read why a stock did or did not trade.' },
      ]),
    );
    await tick();
    fixture.detectChanges();
    // A label, then one plain sentence, never the id run into the text (AO-02).
    const first = details.querySelector('.scope')!;
    expect(first.querySelector('strong')?.textContent).toBe('Risk');
    expect(first.querySelector('.muted')?.textContent).toBe(
      'Read the current risk of your portfolios.',
    );
    expect(details.textContent).not.toContain('riskRisk');
    const boxes = details.querySelectorAll<HTMLInputElement>('input[type=checkbox]');
    boxes[1].checked = true;
    boxes[1].dispatchEvent(new Event('change'));
    el.querySelector('#token-name')!.closest('form')!.dispatchEvent(new Event('submit'));
    const req = await nextRequest(controller, '/api/auth/tokens', 'POST');
    expect(req.request.body.toolsets).toEqual(['decisions']);
    req.flush({ token: 'stk_x', info: { ...TOKEN, id: 'tok_3', name: 'mcp' } });
    (await nextRequest(controller, '/api/auth/tokens')).flush(page([TOKEN]));
    await tick();
  });

  it('asks for at least one scope', async () => {
    const el = await render();
    openForm(el, 'New token…');
    type(el, '#token-name', 'ci');
    const read = el.querySelector<HTMLInputElement>('#token-form input[type="checkbox"]')!;
    read.click();
    el.querySelector('#token-name')!.closest('form')!.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
    expect(el.textContent).toContain('Pick at least one scope.');
    controller.expectNone({ method: 'POST', url: '/api/auth/tokens' });
  });

  it('revokes a token after asking', async () => {
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    const el = await render();
    button(el, 'Revoke').click();
    (await nextRequest(controller, '/api/auth/tokens/tok_1', 'DELETE')).flush(null, {
      status: 204,
      statusText: 'No Content',
    });
    (await nextRequest(controller, '/api/auth/tokens')).flush(page([]));
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('No API tokens');
  });

  it('in token mode, hides password and token creation', async () => {
    const el = await render({ ...TRADER, via: 'token' });
    expect(el.querySelector('#pw-current')).toBeNull();
    expect(el.textContent).toContain('Sign in with your password to create tokens.');
  });

  it('signs out and reloads on the sign-in page (UX-07)', async () => {
    const el = await render();
    button(el, 'Sign out').click();
    (await nextRequest(controller, '/api/auth/logout', 'POST')).flush(null, {
      status: 204,
      statusText: 'No Content',
    });
    await tick();
    expect(hardNavigate).toHaveBeenCalledWith('/login');
  });
});
