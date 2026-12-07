import { DOCUMENT, Injectable, inject, signal } from '@angular/core';

import { type Language, activeLanguage, browserLanguage, isLanguage } from './language';

export const LANGUAGE_STORAGE_KEY = 'stonks.language';

/**
 * The console language a person picks in Profile (REQ-QUAL-I18N-9). Like the
 * theme and the number format it is their own choice on this browser, kept
 * in localStorage; with no choice the browser's first language decides
 * (Greek for a Greek browser, else English). Sets `<html lang>` so screen
 * readers and hyphenation follow it.
 *
 * Instantiated at startup (app.config) so the choice applies before the
 * first page renders.
 */
@Injectable({ providedIn: 'root' })
export class LanguageService {
  private readonly document = inject(DOCUMENT);
  private readonly chosen = signal<Language | null>(readChoice());

  /** The person's own choice, or null for the browser's. */
  readonly choice = this.chosen.asReadonly();
  readonly language = activeLanguage.asReadonly();

  constructor() {
    this.apply(this.chosen() ?? browserLanguage());
  }

  set(language: Language): void {
    if (!isLanguage(language)) return;
    this.chosen.set(language);
    this.apply(language);
    try {
      localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
    } catch {
      // Storage blocked: the choice still applies for this page view.
    }
  }

  private apply(language: Language): void {
    activeLanguage.set(language);
    this.document.documentElement.lang = language;
  }
}

function readChoice(): Language | null {
  try {
    const raw = localStorage.getItem(LANGUAGE_STORAGE_KEY);
    return isLanguage(raw) ? raw : null;
  } catch {
    return null;
  }
}
