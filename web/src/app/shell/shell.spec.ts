import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, ErrorHandler, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { NavigationEnd, Router, provideRouter } from '@angular/router';

import type { HaltView, MeView } from '../api/models';
import { provideApi } from '../api/provide-api';
import { type Permission, allowed } from '../core/auth/permissions';
import { SessionService } from '../core/auth/session.service';
import { StepUpService } from '../core/auth/step-up.service';
import { ShortcutsService } from '../core/commands/shortcuts.service';
import { HaltStateService } from '../core/halts/halt-state.service';
import { ConsoleErrorHandler } from '../core/errors/console-error-handler';
import { ToastService } from '../core/notify/toast.service';
import { type ApiState, ConnectivityService } from '../core/pwa/connectivity.service';
import { Sheet } from '../shared/ui/sheet';
import { TRADER } from '../../testing/auth-fixtures';
import { tick } from '../../testing/http';
import { Shell } from './shell';

@Component({ selector: 'app-today-stub', template: '<h1 tabindex="-1">Today</h1>' })
class TodayPage {
  static made = 0;
  constructor() {
    TodayPage.made += 1;
  }
}

@Component({ selector: 'app-orders-stub', template: '<h1 tabindex="-1">Orders</h1>' })
class OrdersPage {}

/** Its heading needs change detection, as every real page's does. */
@Component({ selector: 'app-filled-stub', template: '<h1 tabindex="-1">{{ title() }}</h1>' })
class FilledPage {
  protected readonly title = signal('Filled in');
}

/** A form with one typed field, one choice made by a press and one link, as on the order ticket. */
@Component({
  selector: 'app-ticket-stub',
  template: `<h1 tabindex="-1">Ticket</h1>
    <input id="qty" [value]="qty()" (input)="qty.set($any($event.target).value)" />
    <button id="sell" type="button" (click)="side.set('sell')">{{ side() }}</button>
    <a id="help" href="/help" (click)="$event.preventDefault()">Help</a>`,
})
class TicketPage {
  static made = 0;
  protected readonly qty = signal('');
  protected readonly side = signal('buy');
  constructor() {
    TicketPage.made += 1;
  }
}

/** A page with its form in a modal sheet. */
@Component({
  selector: 'app-sheet-stub',
  imports: [Sheet],
  template: `<h1 tabindex="-1">Deposits</h1>
    <app-sheet [open]="open()" (dismiss)="open.set(false)"><input id="amount" /></app-sheet>`,
})
class SheetPage {
  readonly open = signal(true);
}

@Component({ selector: 'app-login-stub', template: '<p>Sign in</p>' })
class LoginPage {}

@Component({ selector: 'app-landing-stub', template: '<h1>Landing</h1>' })
class LandingStub {
  static made = 0;
  constructor() {
    LandingStub.made += 1;
  }
}

@Component({ selector: 'app-broken-stub', template: '<h1>{{ boom() }}</h1>' })
class BrokenPage {
  protected boom(): string {
    throw new Error('boom');
  }
}

const me = signal<MeView | null>(TRADER);
/** The connection as the shell sees it, without a timer asking the network. */
const online = signal(true);
const apiState = signal<ApiState>('ok');
const restored = signal(0);

function configureShell(): void {
  me.set(TRADER);
  online.set(true);
  apiState.set('ok');
  TestBed.configureTestingModule({
    providers: [
      ...provideApi(),
      provideHttpClientTesting(),
      provideRouter([
        { path: '', component: TodayPage },
        { path: 'orders', component: OrdersPage },
        { path: 'filled', component: FilledPage },
        { path: 'ticket', component: TicketPage },
        { path: 'sheet', component: SheetPage },
        { path: 'chat', component: OrdersPage, data: { worksOffline: true } },
        { path: 'plain', component: OrdersPage, data: { disclaimer: false } },
        { path: 'broken', component: BrokenPage },
        { path: 'login', component: LoginPage, data: { bare: true } },
        {
          path: 'landing',
          data: { bare: true },
          canActivate: [() => Promise.resolve(true)],
          loadComponent: () => Promise.resolve(LandingStub),
        },
      ]),
      { provide: ErrorHandler, useExisting: ConsoleErrorHandler },
      {
        provide: ConnectivityService,
        useValue: {
          online,
          api: apiState,
          lostAt: signal(Date.now()),
          restored,
          watch: () => undefined,
          answered: () => undefined,
          suspect: () => undefined,
        },
      },
      {
        provide: SessionService,
        useValue: {
          me,
          // No reads: the strip, the bell and the halt poller stay quiet.
          status: () => 'signed-in',
          canRead: () => false,
          viaSession: () => true,
          passkeyReady: () => false,
          isAdmin: () => me()?.role === 'admin',
          can: (p: Permission) => allowed(me(), p),
          csrfToken: () => null,
          load: () => Promise.resolve('signed-in'),
          logout: vi.fn().mockResolvedValue(undefined),
        },
      },
    ],
  });
}

describe('Shell', () => {
  let fixture: ComponentFixture<Shell>;
  let el: HTMLElement;
  let router: Router;

  async function settle(): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  beforeEach(async () => {
    configureShell();
    router = TestBed.inject(Router);
    fixture = TestBed.createComponent(Shell);
    el = fixture.nativeElement;
    fixture.detectChanges();
    await router.navigateByUrl('/');
    await settle();
  });

  it('frames the page: chrome bar, workspace tabs, account menu, session rail and main', () => {
    const chrome = el.querySelector('header.chrome')!;
    expect(chrome.querySelector('app-workspace-menu button[data-open-nav]')).not.toBeNull();
    expect(chrome.querySelector('app-workspace-tabs nav')!.getAttribute('aria-label')).toBe(
      'Trade pages',
    );
    expect(
      chrome.querySelector('app-account-menu button[data-account-button]')!.textContent,
    ).toContain('Ann');
    expect(chrome.querySelector('app-session-strip')).not.toBeNull();
    // One polite and one assertive region, present from the first paint (REQ-QUAL-A11Y-6).
    expect(el.querySelectorAll('app-live-region [aria-live="polite"]').length).toBe(1);
    expect(el.querySelectorAll('app-live-region [aria-live="assertive"]').length).toBe(1);
    expect(el.querySelector('app-bottom-nav nav.bottom-nav')).not.toBeNull();
    expect(el.querySelector('main#main h1')!.textContent).toBe('Today');
  });

  it('fills a new page in before the browser can paint it (REQ-UX-PAGE-8)', async () => {
    // As in the app: change detection runs on its own, a task or a frame later.
    fixture.autoDetectChanges();
    const activated = new Promise<void>((resolve) => {
      const sub = router.events.subscribe((e) => {
        if (!(e instanceof NavigationEnd)) return;
        sub.unsubscribe();
        // Microtasks only: no timer and no frame may come between.
        queueMicrotask(() => queueMicrotask(resolve));
      });
    });
    void router.navigateByUrl('/filled');
    await activated;
    expect(el.querySelector('main#main h1')!.textContent).toBe('Filled in');
  });

  it('says under every page that it is not advice, unless the page has nothing to say it about (REQ-QUAL-COMP-1)', async () => {
    const router = TestBed.inject(Router);
    const line = () =>
      (fixture.nativeElement as HTMLElement).querySelector('footer app-disclaimer');
    for (const [url, shown] of [
      ['/orders', true],
      ['/plain', false],
      ['/filled', true],
    ] as const) {
      await router.navigateByUrl(url);
      fixture.detectChanges();
      expect(line() !== null, url).toBe(shown);
    }
    expect(line()!.textContent).toContain('Not financial advice.');
  });

  it('links the notices and the contact page from the footer of every page (REQ-OPS-DEP-25)', async () => {
    const router = TestBed.inject(Router);
    await router.navigateByUrl('/orders');
    fixture.detectChanges();
    const links = [
      ...(fixture.nativeElement as HTMLElement).querySelectorAll<HTMLAnchorElement>(
        'footer .legal-links a',
      ),
    ].map((a) => a.getAttribute('href'));
    expect(links).toEqual(['/legal/terms', '/legal/privacy', '/legal/risk', '/legal/contact']);
  });

  it('offline, a page shows the offline notice instead of failing reads', async () => {
    online.set(false);
    await settle();
    expect(el.querySelector('main#main app-offline-page')).not.toBeNull();
    expect(el.querySelector('main#main h1')!.textContent).not.toBe('Today');
  });

  describe('a short loss of network (REQ-UX-RESIL-1)', () => {
    /** As ConnectivityService does it: back online counts as answering again. */
    async function lose(): Promise<void> {
      online.set(false);
      await settle();
    }
    async function comeBack(): Promise<void> {
      online.set(true);
      restored.update((n) => n + 1);
      await settle();
    }
    const field = () => el.querySelector<HTMLInputElement>('#qty')!;
    const side = () => el.querySelector<HTMLButtonElement>('#sell')!;
    function type(text: string): void {
      field().value = text;
      field().dispatchEvent(new Event('input', { bubbles: true }));
    }

    beforeEach(async () => {
      await router.navigateByUrl('/ticket');
      await settle();
      TicketPage.made = 0;
    });

    it('keeps the open page and everything typed on it, out of sight until the network is back', async () => {
      type('25');
      side().click();
      await settle();
      await lose();
      // No old figure shows, and nothing under the notice takes a key or a press.
      expect(el.querySelector('main#main app-offline-page')).not.toBeNull();
      const kept = field().closest<HTMLElement>('[hidden]');
      expect(kept).not.toBeNull();
      expect(kept!.hasAttribute('inert')).toBe(true);
      expect(el.querySelector('app-offline-page')!.closest('[hidden]')).toBeNull();

      await comeBack();
      expect(el.querySelector('app-offline-page')).toBeNull();
      expect(field().closest('[hidden], [inert]')).toBeNull();
      expect(field().value).toBe('25');
      expect(side().textContent).toBe('sell');
      expect(TicketPage.made).toBe(0);
      // Its figures are from before the loss, and that is said.
      expect(el.querySelector('[data-notice="stale"]')).not.toBeNull();
    });

    it('builds a page nobody worked on anew, so its figures are read again', async () => {
      el.querySelector<HTMLAnchorElement>('#help')!.click();
      await lose();
      await comeBack();
      expect(TicketPage.made).toBe(1);
      expect(el.querySelector('main#main h1')!.textContent).toBe('Ticket');
      expect(el.querySelector('[data-notice="stale"]')).toBeNull();
    });

    it('keeps a page with only a choice pressed on it', async () => {
      side().click();
      await lose();
      await comeBack();
      expect(TicketPage.made).toBe(0);
      expect(side().textContent).toBe('sell');
    });

    it('puts the focus back in the field it was in', async () => {
      field().focus();
      type('25');
      await lose();
      field().blur();
      await comeBack();
      expect(document.activeElement).toBe(field());
    });

    it('a page opened while offline is read once the network is back', async () => {
      type('25');
      await lose();
      await router.navigateByUrl('/orders');
      await settle();
      expect(el.querySelector('app-offline-page')).not.toBeNull();
      await comeBack();
      expect(el.querySelector('main#main h1')!.textContent).toBe('Orders');
      expect(el.querySelector('[data-notice="stale"]')).toBeNull();
    });

    it('an open sheet of the page steps aside, so Stop trading and the menu still work', async () => {
      const proto = HTMLDialogElement.prototype;
      const real = { showModal: proto.showModal, close: proto.close };
      proto.showModal = function (this: HTMLDialogElement) {
        this.setAttribute('open', '');
      };
      proto.close = function (this: HTMLDialogElement) {
        this.removeAttribute('open');
      };
      try {
        await router.navigateByUrl('/sheet');
        await settle();
        const dialog = () => el.querySelector('app-sheet-stub dialog')!;
        const amount = () => el.querySelector<HTMLInputElement>('#amount')!;
        expect(dialog().hasAttribute('open')).toBe(true);
        amount().value = '100';
        amount().dispatchEvent(new Event('input', { bubbles: true }));
        await lose();
        expect(dialog().hasAttribute('open')).toBe(false);
        await comeBack();
        expect(dialog().hasAttribute('open')).toBe(true);
        expect(amount().value).toBe('100');
      } finally {
        Object.assign(proto, real);
      }
    });

    it('Stonks itself gone and back keeps typed text too, with the focus elsewhere', async () => {
      type('25');
      side().focus();
      apiState.set('unreachable');
      await settle();
      apiState.set('ok');
      restored.update((n) => n + 1);
      await settle();
      expect(TicketPage.made).toBe(0);
      expect(field().value).toBe('25');
      expect(el.querySelector('[data-notice="stale"]')).not.toBeNull();
    });
  });

  it('CHAT-STATE-8, CHAT-PHONE-17: a page marked worksOffline stays, with its own offline state', async () => {
    await router.navigateByUrl('/chat');
    await settle();
    online.set(false);
    await settle();
    expect(el.querySelector('main#main app-offline-page')).toBeNull();
    expect(el.querySelector('main#main h1')!.textContent).toBe('Orders');
  });

  it('renders sign-in bare, without the frame', async () => {
    await router.navigateByUrl('/login');
    await settle();
    expect(el.querySelector('main.bare')).not.toBeNull();
    expect(el.querySelector('header.chrome')).toBeNull();
    expect(el.querySelector('app-bottom-nav')).toBeNull();
    expect(el.querySelector('app-session-strip')).toBeNull();
  });

  it('gives a deputy no frame on any page (REQ-OPS-ABS-2)', async () => {
    me.set({ ...TRADER, role: 'deputy', scopes: ['read', 'stop'] });
    await settle();
    expect(el.querySelector('main.bare')).not.toBeNull();
    expect(el.querySelector('header.chrome')).toBeNull();
    expect(el.querySelector('app-bottom-nav')).toBeNull();
  });

  it('leaving a framed page for sign-in does not build the framed page again', async () => {
    TodayPage.made = 0;
    // As in the app: change detection runs on its own between router steps.
    fixture.autoDetectChanges();
    await router.navigateByUrl('/login');
    await settle();
    expect(el.querySelector('main.bare')).not.toBeNull();
    // A rebuilt Today would read data after sign-out and get refused.
    expect(TodayPage.made).toBe(0);
  });

  it('opens the More sheet from the bottom nav and closes it when a page is picked', async () => {
    const more = el.querySelector<HTMLButtonElement>('app-bottom-nav button[data-open-nav]')!;
    more.click();
    fixture.detectChanges();
    expect(more.getAttribute('aria-expanded')).toBe('true');
    expect(el.querySelector('#more-sheet app-nav')).not.toBeNull();
    el.querySelector<HTMLAnchorElement>('#more-sheet a[href="/orders"]')!.click();
    await settle();
    expect(more.getAttribute('aria-expanded')).toBe('false');
  });

  it("moves focus to the new page's heading after navigation", async () => {
    await router.navigateByUrl('/orders');
    await settle();
    expect(document.activeElement?.textContent).toBe('Orders');
  });

  it('leaves the focus alone when a page writes a choice into its address (REQ-UX-SHELL-20)', async () => {
    await router.navigateByUrl('/orders');
    await settle();
    const control = el.querySelector<HTMLElement>('[data-account-button]')!;
    control.focus();
    await router.navigate([], { queryParams: { sort: 'pe' }, replaceUrl: true });
    await settle();
    expect(router.url).toBe('/orders?sort=pe');
    expect(document.activeElement).toBe(control);
    // A link to the same page with another view is still a move.
    await router.navigateByUrl('/orders?tab=approvals');
    await settle();
    expect(document.activeElement?.textContent).toBe('Orders');
  });

  it('Ctrl+K opens the deferred palette on the first press (UX-44)', async () => {
    expect(el.querySelector('app-command-palette')).toBeNull();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true }));
    expect(TestBed.inject(ShortcutsService).paletteOpen()).toBe(true);
    // The palette asks for strategies and jobs as it opens, so wait by ticks, not whenStable.
    for (let i = 0; i < 20 && !el.querySelector('app-command-palette dialog'); i++) {
      await settle();
    }
    expect(el.querySelector('app-command-palette dialog')).not.toBeNull();
  });

  it('? opens the deferred cheat sheet on the first press (UX-44)', async () => {
    expect(el.querySelector('app-shortcut-help')).toBeNull();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: '?' }));
    await fixture.whenStable();
    fixture.detectChanges();
    expect(el.querySelector('app-shortcut-help #shortcuts-title')).not.toBeNull();
  });

  it('a step-up request loads the deferred prompt (UX-44)', async () => {
    expect(el.querySelector('app-step-up-dialog')).toBeNull();
    void TestBed.inject(StepUpService).prompt('Resume trading');
    await fixture.whenStable();
    fixture.detectChanges();
    expect(el.querySelector('app-step-up-dialog')!.textContent).toContain('Resume trading');
    TestBed.inject(StepUpService).cancel();
  });

  it('turns the rail red while a kill switch is on (UX-51)', () => {
    expect(el.querySelector('header.chrome')!.hasAttribute('data-tone')).toBe(false);
    TestBed.inject(HaltStateService).add({
      id: 1,
      kind: 'kill',
      scope: 'global',
      halt: 'all',
      active: true,
    } as HaltView);
    fixture.detectChanges();
    expect(el.querySelector('header.chrome')!.getAttribute('data-tone')).toBe('kill');
  });

  it('a broken page says so, and the chrome, the toasts and the next page go on (REQ-UX-RESIL-3)', async () => {
    TestBed.inject(ConsoleErrorHandler).log = vi.fn();
    await router.navigateByUrl('/broken');
    await settle();
    expect(el.querySelector('main#main app-section-error')!.textContent).toContain(
      'This page stopped working',
    );
    expect(el.querySelector('header.chrome app-session-strip')).not.toBeNull();
    expect(el.querySelector('app-bottom-nav nav.bottom-nav')).not.toBeNull();
    TestBed.inject(ToastService).info('still here');
    await settle();
    expect(el.querySelector('app-toast-outlet')!.textContent).toContain('still here');

    await router.navigateByUrl('/orders');
    await settle();
    expect(el.querySelector('main#main h1')!.textContent).toBe('Orders');
    expect(el.querySelector('app-section-error')).toBeNull();
  });

  it('builds the page anew when Stonks answers again, unless someone types (REQ-QUAL-RES-12)', async () => {
    const made = TodayPage.made;
    apiState.set('unreachable');
    await settle();
    // The page stays, under a line that says how old it is.
    expect(el.querySelector('main#main h1')!.textContent).toBe('Today');
    expect(el.querySelector('[data-notice="lost"]')).not.toBeNull();
    apiState.set('ok');
    restored.update((n) => n + 1);
    await settle();
    expect(TodayPage.made).toBe(made + 1);
    expect(el.querySelector('main#main h1')!.textContent).toBe('Today');
    expect(el.querySelector('[data-notice]')).toBeNull();

    const draft = document.createElement('textarea');
    document.body.append(draft);
    draft.focus();
    restored.update((n) => n + 1);
    await settle();
    expect(TodayPage.made).toBe(made + 1);
    expect(el.querySelector('[data-notice="stale"]')).not.toBeNull();
    draft.remove();
    await router.navigateByUrl('/orders');
    await settle();
    expect(el.querySelector('[data-notice="stale"]')).toBeNull();
  });
});

describe('Shell, opened on a bare page', () => {
  it('builds the bare page once, not first in the frame and then again', async () => {
    configureShell();
    const router = TestBed.inject(Router);
    const fixture = TestBed.createComponent(Shell);
    LandingStub.made = 0;
    // As in the app: change detection runs on its own between router steps.
    fixture.autoDetectChanges();
    await router.navigateByUrl('/landing');
    for (let i = 0; i < 3; i++) await tick();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('main.bare h1')?.textContent).toBe('Landing');
    expect(LandingStub.made).toBe(1);
  });
});
