import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { AuthService } from '../../api/auth.service';
import { SessionService } from '../auth/session.service';
import { activeLanguage } from './language';
import { LANGUAGE_STORAGE_KEY } from './language.service';
import { LanguageSwitch } from './language-switch';

describe('LanguageSwitch', () => {
  beforeEach(() => {
    activeLanguage.set('en');
    TestBed.configureTestingModule({
      providers: [
        { provide: SessionService, useValue: { me: signal(null) } },
        { provide: AuthService, useValue: { setLanguage: () => Promise.resolve() } },
      ],
    });
  });

  afterEach(() => {
    localStorage.removeItem(LANGUAGE_STORAGE_KEY);
    activeLanguage.set('en');
    document.documentElement.lang = 'en';
  });

  function render() {
    const fixture = TestBed.createComponent(LanguageSwitch);
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('offers EN and ΕΛ, each named in its own language', () => {
    const { el } = render();
    const buttons = [...el.querySelectorAll<HTMLButtonElement>('button')];
    expect(buttons.map((b) => b.getAttribute('lang'))).toEqual(['en', 'el']);
    const shown = buttons.map((b) => b.querySelector('[aria-hidden="true"]')!.textContent!.trim());
    const named = buttons.map((b) => b.querySelector('.visually-hidden')!.textContent!.trim());
    expect(shown).toEqual(['EN', 'ΕΛ']);
    expect(named).toEqual(['English', 'Ελληνικά']);
    expect(buttons[0].getAttribute('aria-pressed')).toBe('true');
    expect(buttons[1].getAttribute('aria-pressed')).toBe('false');
    expect(el.querySelector('[role="group"]')!.getAttribute('aria-label')).toBe('Language');
  });

  it('switches at once, without a reload, and remembers it on this browser', () => {
    const { fixture, el } = render();
    el.querySelector<HTMLButtonElement>('button[lang="el"]')!.click();
    fixture.detectChanges();
    expect(activeLanguage()).toBe('el');
    expect(document.documentElement.lang).toBe('el');
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe('el');
    expect(el.querySelector('button[lang="el"]')!.getAttribute('aria-pressed')).toBe('true');
    // The group's name follows the language too.
    expect(el.querySelector('[role="group"]')!.getAttribute('aria-label')).toBe('Γλώσσα');
  });
});
