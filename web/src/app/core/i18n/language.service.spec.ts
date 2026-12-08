import { TestBed } from '@angular/core/testing';

import { activeLanguage } from './language';
import { LANGUAGE_STORAGE_KEY, LanguageService } from './language.service';

describe('LanguageService', () => {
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
});
