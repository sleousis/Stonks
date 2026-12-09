import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { AuthService } from '../../api/auth.service';
import type { MeView } from '../../api/models';
import { TRADER } from '../../../testing/auth-fixtures';
import { SessionService } from '../auth/session.service';
import { activeLanguage } from './language';
import { t } from './translate';
import { LANGUAGE_STORAGE_KEY, LanguageService } from './language.service';

describe('LanguageService', () => {
  const me = signal<MeView | null>(null);
  let saved: (string | null)[];
  let saveFails = false;

  beforeEach(() => {
    me.set(null);
    saved = [];
    saveFails = false;
    TestBed.configureTestingModule({
      providers: [
        { provide: SessionService, useValue: { me } },
        {
          provide: AuthService,
          useValue: {
            setLanguage: (language: string | null) => {
              saved.push(language);
              return saveFails
                ? Promise.reject(new Error('offline'))
                : Promise.resolve({ language });
            },
          },
        },
      ],
    });
  });

  afterEach(() => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    activeLanguage.set('en');
    document.documentElement.lang = 'en';
  });

  it('applies a stored choice before the first page renders', () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, 'el');
    const service = TestBed.inject(LanguageService);
    expect(service.language()).toBe('el');
    expect(document.documentElement.lang).toBe('el');
  });

  it('applies the account language and loads its text before a page is built', async () => {
    // ACHAT-E2E-57 on CI: a new device built the chat in English while the
    // account said Greek, because the page came before the Greek text.
    me.set({ ...TRADER, language: 'el' } as MeView);
    const service = TestBed.inject(LanguageService);
    await service.followAccount();
    expect(activeLanguage()).toBe('el');
    expect(t('Message the assistant')).toBe('Μήνυμα στον βοηθό');
  });

  it('keeps a new choice and sets the page language', () => {
    const service = TestBed.inject(LanguageService);
    service.set('el');
    expect(activeLanguage()).toBe('el');
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe('el');
    expect(document.documentElement.lang).toBe('el');
    service.set('en');
    expect(activeLanguage()).toBe('en');
  });

  it('ignores a stored value it does not know', () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, 'xx');
    const service = TestBed.inject(LanguageService);
    expect(service.choice()).toBeNull();
  });

  it('toggle switches between English and Greek', () => {
    const service = TestBed.inject(LanguageService);
    service.set('en');
    service.toggle();
    expect(service.language()).toBe('el');
    service.toggle();
    expect(service.language()).toBe('en');
  });

  it('signed out, the choice stays on this browser only', () => {
    const service = TestBed.inject(LanguageService);
    service.set('el');
    expect(saved).toEqual([]);
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe('el');
  });

  it('signed in, the choice is kept on the account too', () => {
    me.set({ ...TRADER, language: null });
    const service = TestBed.inject(LanguageService);
    TestBed.tick();
    service.set('el');
    expect(saved).toEqual(['el']);
    // The same language again asks nothing.
    service.set('el');
    expect(saved).toEqual(['el']);
  });

  it('an API token keeps the choice on this browser (the route is for sessions)', () => {
    me.set({ ...TRADER, via: 'token', language: null });
    const service = TestBed.inject(LanguageService);
    TestBed.tick();
    service.set('el');
    expect(saved).toEqual([]);
  });

  it("the account's language wins after sign-in, and is remembered here", () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, 'en');
    const service = TestBed.inject(LanguageService);
    expect(service.language()).toBe('en');
    me.set({ ...TRADER, language: 'el' });
    TestBed.tick();
    expect(service.language()).toBe('el');
    expect(document.documentElement.lang).toBe('el');
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe('el');
    expect(saved).toEqual([]);
  });

  it('an account with no language keeps the browser choice', () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, 'el');
    const service = TestBed.inject(LanguageService);
    me.set({ ...TRADER, language: null });
    TestBed.tick();
    expect(service.language()).toBe('el');
  });

  it('a later refresh of the same account does not undo a switch made here', () => {
    me.set({ ...TRADER, language: 'el' });
    const service = TestBed.inject(LanguageService);
    TestBed.tick();
    expect(service.language()).toBe('el');
    service.set('en');
    // `me` is set again (a step-up refreshes it) with the value from sign-in.
    me.set({ ...TRADER, language: 'el', mfa_fresh: true });
    TestBed.tick();
    expect(service.language()).toBe('en');
  });

  it('a failed save still switches the console', async () => {
    me.set({ ...TRADER, language: null });
    saveFails = true;
    const service = TestBed.inject(LanguageService);
    TestBed.tick();
    service.set('el');
    await Promise.resolve();
    expect(service.language()).toBe('el');
  });
});
