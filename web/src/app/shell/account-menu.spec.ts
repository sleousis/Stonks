import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { AuthService } from '../api/auth.service';
import { HealthService } from '../api/health.service';
import type { MeView } from '../api/models';
import { type Permission, allowed } from '../core/auth/permissions';
import { SessionService } from '../core/auth/session.service';
import { activeLanguage } from '../core/i18n/language';
import { LANGUAGE_STORAGE_KEY } from '../core/i18n/language.service';
import { TRADER, VIEWER } from '../../testing/auth-fixtures';
import { AccountMenu, initials } from './account-menu';
import { NavState } from './nav';
import type { NavItem } from './nav-items';

describe('AccountMenu', () => {
  const me = signal<MeView | null>(TRADER);
  const session = {
    me,
    canRead: () => true,
    isAdmin: () => me()?.role === 'admin',
    can: (p: Permission) => allowed(me(), p),
  };

  const unread = signal(false);
  const nav = {
    unread: () => unread(),
    dot: (item: NavItem) => item.path === '/whats-new' && unread(),
  };

  let statusUrl: string | null = null;
  const health = { statusPage: () => Promise.resolve({ url: statusUrl }) };
  const savedLanguages: (string | null)[] = [];
  const auth = {
    setLanguage: (language: string | null) => {
      savedLanguages.push(language);
      return Promise.resolve({ language });
    },
  };

  afterEach(() => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    activeLanguage.set('en');
    document.documentElement.lang = 'en';
    savedLanguages.length = 0;
    unread.set(false);
  });

  function render(user: MeView | null) {
    me.set(user);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: SessionService, useValue: session },
        { provide: HealthService, useValue: health },
        { provide: AuthService, useValue: auth },
        { provide: NavState, useValue: nav },
      ],
    });
    const fixture = TestBed.createComponent(AccountMenu);
    fixture.detectChanges();
    return fixture;
  }

  function open(fixture: ReturnType<typeof render>): HTMLElement {
    const el = fixture.nativeElement as HTMLElement;
    el.querySelector<HTMLButtonElement>('button[data-account-button]')!.click();
    fixture.detectChanges();
    return el;
  }

  it('links the public status page in a new tab when one is set', async () => {
    statusUrl = 'https://status.example.net:8443/';
    const fixture = render(TRADER);
    const el = open(fixture);
    await fixture.whenStable();
    fixture.detectChanges();
    const link = el.querySelector<HTMLAnchorElement>('a.status-link')!;
    expect(link.getAttribute('href')).toBe('https://status.example.net:8443/');
    expect(link.target).toBe('_blank');
    expect(link.rel).toContain('noopener');
    statusUrl = null;
  });

  it("marks What's new with a dot and words while there is something to read (REQ-UX-NEWS-4)", () => {
    unread.set(true);
    const fixture = render(TRADER);
    const el = open(fixture);
    const button = el.querySelector('button[data-account-button]')!;
    expect(button.querySelector('.unseen-dot')?.getAttribute('aria-hidden')).toBe('true');
    expect(button.textContent).toContain('(new updates to read)');
    const marked = [...el.querySelectorAll('.account li a')].filter((a) =>
      a.querySelector('.unseen-dot'),
    );
    expect(marked.map((a) => a.getAttribute('href'))).toEqual(['/whats-new']);
    unread.set(false);
    fixture.detectChanges();
    expect(el.querySelector('.unseen-dot')).toBeNull();
    expect(button.textContent).not.toContain('(new updates to read)');
  });

  it('shows no status link when none is set', async () => {
    statusUrl = null;
    const fixture = render(TRADER);
    const el = open(fixture);
    await fixture.whenStable();
    fixture.detectChanges();
    expect(el.querySelector('a.status-link')).toBeNull();
  });

  it('tells a viewer plainly what the role means (REQ-UX-ROLE-7)', () => {
    const el = open(render(VIEWER));
    const line = el.querySelector('.who-role');
    expect(line?.textContent?.trim()).toBe('Viewer: sees everything, changes nothing.');
  });

  it('shows a trader only the role word', () => {
    const el = open(render(TRADER));
    expect(el.querySelector('.who-role')?.textContent?.trim()).toBe('Trader');
  });

  it('makes initials from the name', () => {
    expect(initials('Ada Admin')).toBe('AA');
    expect(initials('Ann')).toBe('A');
    expect(initials('  ')).toBe('?');
  });

  it('sits behind the avatar, with the account pages, the theme and Sign out (UX-10)', () => {
    const fixture = render(TRADER);
    const button = (fixture.nativeElement as HTMLElement).querySelector('button')!;
    expect(button.getAttribute('aria-label')).toBeNull();
    expect(button.querySelector('.visually-hidden')!.textContent!.trim()).toBe(
      'Ann, Trader. Account menu',
    );
    expect(button.getAttribute('aria-expanded')).toBe('false');
    const el = open(fixture);
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect(el.querySelector('.who')!.textContent).toContain('Trader');
    const items = [...el.querySelectorAll('ul[aria-label="Account"] a span')].map((e) =>
      e.textContent?.trim(),
    );
    // Account is the avatar menu only: Settings moved to System and Profile (F24).
    expect(items).toEqual([
      'Profile',
      'Notifications',
      'Price alerts',
      "What's new",
      'Get set up',
      'Help',
    ]);
    expect(el.querySelector('a[href="/welcome"]')).not.toBeNull();
    const themes = [
      ...el.querySelectorAll('[role="radiogroup"][aria-label="Theme"] [role="radio"]'),
    ].map((b) => b.textContent?.trim());
    expect(themes).toEqual(['System', 'Light', 'Dark']);
    expect(el.textContent).toContain('Hide money amounts');
  });

  it('closes after a choice and asks the shell to sign out', () => {
    const fixture = render(TRADER);
    const signOut = vi.fn();
    fixture.componentInstance.signOut.subscribe(signOut);
    const el = open(fixture);
    el.querySelector<HTMLButtonElement>('button.sign-out')!.click();
    fixture.detectChanges();
    expect(signOut).toHaveBeenCalled();
    expect(el.querySelector('#account-menu')).toBeNull();
  });

  it('closes when the keyboard leaves it, so it never covers the focus (REQ-UX-SHELL-21)', () => {
    const fixture = render(TRADER);
    const el = open(fixture);
    const last = el.querySelector<HTMLElement>('button.sign-out')!;
    const inside = el.querySelector<HTMLElement>('[data-account-button]')!;
    last.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: inside }));
    fixture.detectChanges();
    expect(el.querySelector('#account-menu')).not.toBeNull();
    last.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: document.body }));
    fixture.detectChanges();
    expect(el.querySelector('#account-menu')).toBeNull();
  });

  it('offers sign-in when nobody is signed in', () => {
    const el = render(null).nativeElement as HTMLElement;
    expect(el.querySelector('button[data-account-button]')).toBeNull();
    expect(el.querySelector('a[href="/login"]')!.textContent).toContain('Sign in');
  });

  it('switches English and Greek in one press, in place, and keeps it on the account', () => {
    const fixture = render(TRADER);
    const el = open(fixture);
    const group = el.querySelector('[role="radiogroup"][aria-label="Language"]')!;
    const options = [...group.querySelectorAll<HTMLButtonElement>('[role="radio"]')];
    expect(options.map((b) => [b.textContent!.trim(), b.getAttribute('lang')])).toEqual([
      ['English', 'en'],
      ['Ελληνικά', 'el'],
    ]);
    expect(options[0].getAttribute('aria-checked')).toBe('true');
    options[1].click();
    fixture.detectChanges();
    expect(activeLanguage()).toBe('el');
    expect(document.documentElement.lang).toBe('el');
    expect(savedLanguages).toEqual(['el']);
    // The menu stays open and already reads in Greek.
    expect(el.querySelector('#account-menu')).not.toBeNull();
    expect(el.querySelector('button.sign-out')!.textContent!.trim()).toBe('Αποσύνδεση');
    expect(options[1].getAttribute('aria-checked')).toBe('true');
  });
});
