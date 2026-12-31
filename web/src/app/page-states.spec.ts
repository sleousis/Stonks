import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { type Route, type Routes, provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';

import { ADMIN } from '../testing/auth-fixtures';
import { page, tick } from '../testing/http';
import { book } from '../testing/portfolio-fixtures';
import { provideApi } from './api/provide-api';
import { SessionService } from './core/auth/session.service';
import { PortfolioContextService } from './core/portfolio/portfolio-context.service';
import { routes } from './app.routes';

/**
 * The states every page shares (REQ-UX-STATE-1, docs/states.md): while its
 * reads run, when each of them fails, when the server refuses them and when
 * nothing answers. One test per page and state, over the real routes.
 */

/** Pages with no read of their own: built in text, or a form that only writes. */
const NO_READ = new Set([
  // Asks for a ticker. The list to jump between is a help, hidden without one.
  '/charts',
  // The old address: its guard sends everyone to Profile or System settings.
  '/settings',
  '/connections/callback',
  '/connections/import',
  '/demo',
  '/deputy',
  '/help/glossary',
  '/help/runbooks',
  '/help/tasks/:id',
  '/landing',
  '/legal/:kind',
  '/login',
  '/no-access',
  '/password/forgot',
  '/password/invite',
  '/password/reset',
  '/recovery/confirm',
  '/alert-email/confirm',
  '/signup',
  '/signup/sent',
  '/signup/verify',
  '/signup/waiting',
]);

interface Page {
  address: string;
  route: Route;
}

/**
 * Every page with its whole address, inside the pages that frame it (Orders
 * draws its title around its views). Guards are left out: they have their
 * own tests.
 */
async function pagesOf(
  list: Routes,
  base = '',
  frame: (route: Route) => Route = (r) => r,
): Promise<Page[]> {
  const out: Page[] = [];
  for (const route of list) {
    if (route.path === '**' || route.redirectTo !== undefined) continue;
    const { path = '', loadComponent, data, title } = route;
    const address = [base, path].filter(Boolean).join('/');
    const loaded = (await route.loadChildren?.()) as { default: Routes } | undefined;
    const children = [...(route.children ?? []), ...(loaded?.default ?? [])];
    if (loadComponent && !children.some((c) => c.path === '')) {
      out.push({ address: `/${address}`, route: frame({ path, loadComponent, data, title }) });
    }
    const inside = (child: Route) => frame({ path, loadComponent, data, children: [child] });
    out.push(...(await pagesOf(children, address, inside)));
  }
  return out.filter((p, i) => out.findIndex((q) => q.address === p.address) === i);
}

const pages = await pagesOf(routes);

type Answer = (path: string) => { body: object; status: number; statusText: string } | 'offline';

const failed: Answer = () => ({
  body: { title: 'Error', status: 500, detail: 'It broke.' },
  status: 500,
  statusText: 'Server Error',
});
const refused: Answer = () => ({
  body: { title: 'Forbidden', status: 403, code: 'forbidden', detail: 'Your role may not.' },
  status: 403,
  statusText: 'Forbidden',
});
const offline: Answer = () => 'offline';

describe.each(pages)('the shared states of $address', ({ address, route }) => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<unknown>;

  beforeEach(() => {
    // A read that could not reach Stonks is sent again after 0.5, 1 and 2 s
    // (core/http/retry.ts): those waits pass at once here.
    const real = globalThis.setInterval;
    vi.spyOn(globalThis, 'setInterval').mockImplementation(((run: () => void, ms?: number) =>
      real(run, [500, 1000, 2000].includes(ms ?? 0) ? 0 : ms)) as typeof setInterval);
  });

  afterEach(() => vi.restoreAllMocks());

  async function open(): Promise<HTMLElement> {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([route], withComponentInputBinding()),
      ],
    });
    http = TestBed.inject(HttpTestingController);
    // Known before any page is built, as the guards make sure.
    const ready = [
      TestBed.inject(SessionService).load(),
      TestBed.inject(PortfolioContextService).load(),
    ];
    for (let i = 0; i < 5; i++) {
      await tick();
      for (const req of http.match((r) => known(r.url) !== null))
        req.flush(known(req.request.url)!);
    }
    await Promise.all(ready);
    const harness = await RouterTestingHarness.create();
    fixture = harness.fixture;
    await harness.navigateByUrl(address.replace(/:\w+/g, '1'));
    await settle();
    return fixture.nativeElement as HTMLElement;
  }

  async function settle(): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  /** Who is signed in and their portfolio always load: the page is what is tested. */
  function known(url: string): object | null {
    const path = url.split('?')[0];
    if (path === '/api/auth/me') return ADMIN;
    if (path === '/api/portfolios') {
      return page([book({ id: 'pf_1', name: 'Paper', is_default: true })]);
    }
    return null;
  }

  /** Answers every read until the page asks for nothing more. Returns how many it answered. */
  async function answerAll(answer: Answer): Promise<number> {
    let count = 0;
    for (let quiet = 0; quiet < 3;) {
      const open = http.match(() => true).filter((r) => !r.cancelled);
      quiet = open.length ? 0 : quiet + 1;
      for (const req of open) {
        const body = known(req.request.url);
        const said = answer(req.request.url);
        if (body) req.flush(body);
        else if (said === 'offline') req.error(new ProgressEvent('error'));
        else req.flush(said.body, { status: said.status, statusText: said.statusText });
        if (!body) count++;
      }
      await settle();
    }
    return count;
  }

  const said = (el: HTMLElement) =>
    [...el.querySelectorAll('[role="alert"], [role="status"], .callout, app-error-state')]
      .map((n) => n.textContent?.trim() ?? '')
      .join(' ');

  it('has its title before any answer, and says that it loads', async () => {
    const el = await open();
    const waiting = http.match(() => true).length > 0;
    expect(el.querySelector('h1')).not.toBeNull();
    if (waiting && !NO_READ.has(address)) {
      expect(el.querySelector('[role="status"], [aria-busy="true"]')).not.toBeNull();
    }
  });

  it.each([
    ['a failed read', failed],
    ['a refused read', refused],
    ['no connection', offline],
  ])('keeps its title and says so after %s', async (_name, answer) => {
    const el = await open();
    const count = await answerAll(answer);
    expect(el.querySelector('h1')).not.toBeNull();
    expect(el.querySelector('app-section-error')).toBeNull();
    if (count > 0 && !NO_READ.has(address)) expect(said(el)).not.toBe('');
  });
});
