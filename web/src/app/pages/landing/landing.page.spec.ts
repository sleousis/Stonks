import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import {
  type ActivatedRouteSnapshot,
  type CanActivateFn,
  Router,
  type RouterStateSnapshot,
  UrlTree,
  convertToParamMap,
  provideRouter,
} from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { activeFormat, browserFormat } from '../../core/format/format';
import { SessionService, type SessionStatus } from '../../core/auth/session.service';
import { TRADER, UNAUTHORIZED, problem } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { LandingPage, SAMPLE_TAPE } from './landing.page';
import { landingGuard } from './landing.routes';

const SIGNUP_OPEN = {
  mode: 'open',
  email_available: true,
  captcha: { provider: 'none', site_key: null },
  versions: { terms: 1, privacy: 1, risk: 1 },
  password: { min: 12, max: 256 },
};

/** Mon 7 Dec 2026: the NYSE trades 14:30 to 21:00 UTC, 15:30 to 22:00 in Berlin. */
const MARKET = {
  calendar: 'XNYS',
  is_open: true,
  today: {
    date: '2026-12-07',
    pre_open: '2026-12-07T14:00:00Z',
    open: '2026-12-07T14:30:00Z',
    close: '2026-12-07T21:00:00Z',
  },
  next: {
    date: '2026-12-08',
    pre_open: '2026-12-08T14:00:00Z',
    open: '2026-12-08T14:30:00Z',
    close: '2026-12-08T21:00:00Z',
  },
};

describe('LandingPage', () => {
  let fixture: ComponentFixture<LandingPage>;
  let controller: HttpTestingController;
  let navigate: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    sessionStorage.clear();
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
  });

  afterEach(() => {
    for (const req of controller.match('/api/auth/signup')) req.flush(SIGNUP_OPEN);
    for (const req of controller.match('/api/schedule/market')) req.flush(MARKET);
    controller.verify();
  });

  function render(next?: string) {
    fixture = TestBed.createComponent(LandingPage);
    if (next) fixture.componentRef.setInput('next', next);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function type(el: HTMLElement, selector: string, value: string) {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  function submit(el: HTMLElement) {
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
  }

  async function settle() {
    await tick();
    fixture.detectChanges();
  }

  it('renders the thesis, the sign-in ticket and the labelled sample tape', () => {
    const el = render();
    expect(el.querySelector('h1')?.textContent).toContain('From idea to live trade');
    expect(el.querySelector('#ticket-title')?.textContent?.trim()).toBe('Sign in');
    expect(el.querySelector('#tape-title')?.textContent).toContain('Sample day');
    expect(el.querySelector('#tape-title')?.textContent).toContain('Not real orders');
    const rows = el.querySelectorAll('.tape .row');
    expect(rows).toHaveLength(SAMPLE_TAPE.length);
    expect(rows[0].textContent).toContain('15:12:04');
    expect(el.querySelectorAll('.tape .row.halt')).toHaveLength(1);
    // One LIVE mark on the page, the only brass.
    expect(el.querySelectorAll('.stamp[data-mode="live"]')).toHaveLength(1);
  });

  it('ends with the not-advice line, the notices and the contact page (REQ-QUAL-COMP-1, -7)', () => {
    const foot = render().querySelector('footer')!;
    expect(foot.textContent).toContain('Not financial advice.');
    const links = [...foot.querySelectorAll('a')].map((a) => a.getAttribute('href'));
    expect(links).toEqual(['/legal/terms', '/legal/privacy', '/legal/risk', '/legal/contact']);
  });

  it('stamps the sign-in ticket as an account door, not as paper or live money (F27, F104)', () => {
    const el = render();
    const ticket = el.querySelector('.signin')!;
    expect(ticket.querySelector('app-mode-stamp')).toBeNull();
    expect(ticket.querySelector('.door-stamp')?.textContent?.trim()).toBe('Account');
    expect(ticket.textContent).not.toContain('session request');
    expect(ticket.querySelector('.next-step')?.textContent).toContain(
      'a code from your authenticator app',
    );
  });

  it('invites a stranger to create an account, and never says invite only (5.1, L1 to L3)', () => {
    const el = render();
    expect(el.textContent).not.toContain('By invite');
    expect(el.textContent).not.toContain('No public sign-up');
    expect(el.querySelector('.strip')?.textContent).toContain(
      'Paper first. Live only after checks.',
    );
    const join = el.querySelector<HTMLAnchorElement>('.join a')!;
    expect(join.textContent?.trim()).toBe('Create account');
    expect(join.getAttribute('href')).toBe('/signup');
    expect(el.querySelector('.join')?.textContent).toContain(
      "New to Stonks? Create an account. It's free and starts with paper money.",
    );
    expect(el.querySelector<HTMLAnchorElement>('a.forgot')?.getAttribute('href')).toBe(
      '/password/forgot',
    );
  });

  it('hides the button and says to ask an admin when sign-up is closed (D3)', async () => {
    const el = render();
    (await nextRequest(controller, '/api/auth/signup')).flush({ ...SIGNUP_OPEN, mode: 'closed' });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.join a')).toBeNull();
    expect(el.querySelector('.join')?.textContent?.trim()).toBe('Need an account? Ask an admin.');
  });

  it('explains every tape row on hover and focus, one at a time', () => {
    const el = render();
    const rows = Array.from(el.querySelectorAll<HTMLElement>('.tape .row'));
    const why = (i: number) => el.querySelector<HTMLElement>(`#tape-why-${i}`)!;
    const btn = (i: number) => rows[i].querySelector<HTMLButtonElement>('button.row-main')!;
    // Closed by default, wired as disclosures.
    rows.forEach((_, i) => {
      expect(btn(i).getAttribute('aria-expanded')).toBe('false');
      expect(btn(i).getAttribute('aria-controls')).toBe(`tape-why-${i}`);
      expect(why(i).hidden).toBe(true);
    });

    rows[5].dispatchEvent(new Event('mouseenter'));
    fixture.detectChanges();
    expect(btn(5).getAttribute('aria-expanded')).toBe('true');
    expect(why(5).hidden).toBe(false);
    expect(why(5).textContent).toContain('held until a person clears it');

    // Keyboard focus opens a row too; hover wins while it lasts.
    btn(1).dispatchEvent(new Event('focus'));
    fixture.detectChanges();
    expect(why(1).hidden).toBe(true);
    rows[5].dispatchEvent(new Event('mouseleave'));
    fixture.detectChanges();
    expect(why(5).hidden).toBe(true);
    expect(why(1).hidden).toBe(false);

    btn(1).dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    fixture.detectChanges();
    expect(why(1).hidden).toBe(true);
  });

  it('gives every sample row an explanation of the sample flow only', () => {
    for (const row of SAMPLE_TAPE) {
      expect(row.explain.length).toBeGreaterThan(20);
      expect(row.explain).not.toMatch(/—|profit|return of|guarantee/i);
    }
  });

  it('draws the background as decoration only, behind the hero', () => {
    const el = render();
    const flow = el.querySelector('.flow')!;
    expect(flow.getAttribute('aria-hidden')).toBe('true');
    // The test DOM has no motion support: the page stays as built, settled.
    expect(el.querySelector('canvas')).toBeNull();
    // The line is named as a replay, with the sample's own time beside it.
    expect(el.querySelector('.replay-cap')?.textContent).toMatch(
      /Replay of a sample day\s+\d\d:\d\d/,
    );
  });

  describe('the session strip, on the real clock', () => {
    beforeEach(() => {
      vi.useFakeTimers({ toFake: ['Date'] });
      activeFormat.set({ locale: 'en-GB', timeZone: 'Europe/Berlin', dateStyle: 'iso' });
    });
    afterEach(() => {
      vi.useRealTimers();
      activeFormat.set(browserFormat());
    });

    it('shows the real US session and the time now, from the exchange calendar', async () => {
      vi.setSystemTime(new Date('2026-12-07T17:42:30Z'));
      const el = render();
      (await nextRequest(controller, '/api/schedule/market')).flush(MARKET);
      await settle();
      const strip = el.querySelector('.strip')!;
      expect(strip.querySelector('.at-now')?.textContent).toMatch(/Now\s+18:42/);
      expect(strip.querySelector('.label.at-open')?.textContent).toMatch(/Open\s+15:30/);
      expect(strip.querySelector('.label.at-close')?.textContent).toMatch(/Close\s+22:00/);
      expect(strip.querySelector('.market')?.textContent?.trim()).toBe('US market open');
      expect(strip.querySelector('.market-next')?.textContent?.trim()).toBe('Closes 22:00');
      expect(strip.querySelector('.rail')?.getAttribute('aria-label')).toBe(
        'US market open. Closes 22:00. Now 18:42, your time (Europe/Berlin). Today: open 15:30, close 22:00.',
      );
      // No made-up time or sample halt sits on the real rail any more.
      expect(strip.textContent).not.toContain('Sample');
      expect(strip.querySelector('.halt-tick')).toBeNull();
    });

    it('says plainly when the market is closed and when it opens', async () => {
      vi.setSystemTime(new Date('2026-12-05T10:00:00Z')); // Saturday
      const el = render();
      (await nextRequest(controller, '/api/schedule/market')).flush({
        ...MARKET,
        is_open: false,
        today: null,
        next: MARKET.today,
      });
      await settle();
      expect(el.querySelector('.strip .market')?.textContent?.trim()).toBe('US market closed');
      expect(el.querySelector('.strip .market-next')?.textContent?.trim()).toBe('Opens Mon 15:30');
    });

    it('keeps the regular hours when the calendar cannot be read', async () => {
      vi.setSystemTime(new Date('2026-12-07T17:42:00Z'));
      const el = render();
      (await nextRequest(controller, '/api/schedule/market')).flush(
        problem(503, 'market calendar unavailable'),
        { status: 503, statusText: 'Service Unavailable' },
      );
      await settle();
      expect(el.querySelector('.strip .market')?.textContent?.trim()).toBe('US market open');
      expect(el.querySelector('.strip .market-next')?.textContent?.trim()).toBe('Closes 22:00');
    });
  });

  it('offers to replay the day', () => {
    const el = render();
    const replay = el.querySelector<HTMLButtonElement>('button.replay:not(.pause)');
    expect(replay?.textContent?.trim()).toBe('Replay the day');
    replay!.click();
    fixture.detectChanges();
    expect(el.querySelectorAll('.tape .row')).toHaveLength(SAMPLE_TAPE.length);
  });

  it('pauses the moving picture, and keeps the choice on this device (WCAG 2.2.2)', () => {
    localStorage.removeItem('stonks.landing.paused');
    let el = render();
    const pause = () => el.querySelector<HTMLButtonElement>('button.pause')!;
    expect(pause().textContent?.trim()).toBe('Pause');
    pause().click();
    fixture.detectChanges();
    expect(pause().textContent?.trim()).toBe('Play');
    fixture.destroy();
    el = render();
    expect(pause().textContent?.trim()).toBe('Play');
    // The sample day is all there, not stopped before its first row.
    expect(el.querySelectorAll('.tape .row.lit')).toHaveLength(SAMPLE_TAPE.length);
    pause().click();
    fixture.detectChanges();
    expect(localStorage.getItem('stonks.landing.paused')).toBe('0');
    localStorage.removeItem('stonks.landing.paused');
  });

  it('keeps the sample tape in time order', () => {
    const times = SAMPLE_TAPE.map((r) => r.time);
    expect([...times].sort()).toEqual(times);
  });

  it('asks for both fields before it calls the API', () => {
    const el = render();
    submit(el);
    fixture.detectChanges();
    expect(el.querySelector('#landing-email-error')?.textContent).toContain('Enter your email');
    expect(el.querySelector('#landing-password-error')).not.toBeNull();
    controller.expectNone('/api/auth/login');
  });

  it('signs in with the password, then hands off to the second-factor step', async () => {
    const el = render('/lab');
    type(el, '#landing-email', ' ann@example.com ');
    type(el, '#landing-password', 'secret');
    submit(el);

    const login = await nextRequest(controller, '/api/auth/login', 'POST');
    expect(login.request.body).toEqual({ email: 'ann@example.com', password: 'secret' });
    login.flush({ user_id: 'usr_1', display_name: 'Ann', next_step: 'verify', csrf_token: 'c' });
    await settle();

    const session = TestBed.inject(SessionService);
    expect(session.status()).toBe('mfa-pending');
    expect(session.step()).toBe('verify');
    expect(navigate).toHaveBeenCalledWith(['/login'], {
      queryParams: { step: 'code', next: '/lab' },
    });
  });

  it('never hands off to an outside address', async () => {
    const el = render('https://evil.example');
    type(el, '#landing-email', 'ann@example.com');
    type(el, '#landing-password', 'secret');
    submit(el);
    const login = await nextRequest(controller, '/api/auth/login', 'POST');
    login.flush({ user_id: 'usr_1', display_name: 'Ann', next_step: 'enrol', csrf_token: 'c' });
    await settle();
    expect(navigate).toHaveBeenCalledWith(['/login'], { queryParams: { step: 'code', next: '/' } });
  });

  it('shows a refused password and points to the admin after two tries', async () => {
    const el = render();
    type(el, '#landing-email', 'ann@example.com');
    type(el, '#landing-password', 'wrong');
    submit(el);
    (await nextRequest(controller, '/api/auth/login', 'POST')).flush(
      problem(401, 'Wrong email or password.'),
      UNAUTHORIZED,
    );
    await settle();
    const alert = () => el.querySelector('[role="alert"]')?.textContent ?? '';
    expect(alert()).toContain('Wrong email or password.');
    expect(alert()).not.toContain('Forgot your password');

    type(el, '#landing-password', 'wrong again');
    submit(el);
    (await nextRequest(controller, '/api/auth/login', 'POST')).flush(
      problem(401, 'Wrong email or password.'),
      UNAUTHORIZED,
    );
    await settle();
    expect(alert()).toContain('Use the link below to reset it.');
    expect(navigate).not.toHaveBeenCalled();
  });
});

describe('landingGuard', () => {
  function run(status: SessionStatus, next: string | null = null) {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        {
          provide: SessionService,
          useValue: { load: async () => status, status: () => status, me: () => TRADER },
        },
      ],
    });
    const route = {
      queryParamMap: convertToParamMap(next ? { next } : {}),
    } as unknown as ActivatedRouteSnapshot;
    const guard: CanActivateFn = landingGuard;
    return TestBed.runInInjectionContext(() =>
      guard(route, { url: '/landing' } as RouterStateSnapshot),
    );
  }

  function serialize(result: unknown): string {
    expect(result).toBeInstanceOf(UrlTree);
    return TestBed.inject(Router).serializeUrl(result as UrlTree);
  }

  it('sends a signed-in visitor straight to the console home', async () => {
    expect(serialize(await run('signed-in'))).toBe('/');
  });

  it('sends a signed-in visitor on to where they were heading', async () => {
    expect(serialize(await run('signed-in', '/lab'))).toBe('/lab');
  });

  it('sends a half-done sign-in to the second factor', async () => {
    expect(serialize(await run('mfa-pending', '/lab'))).toBe('/login?step=code&next=%2Flab');
  });

  it('shows the page to everyone signed out', async () => {
    expect(await run('signed-out')).toBe(true);
  });
});
