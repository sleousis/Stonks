import { DOCUMENT, Injectable, inject, signal } from '@angular/core';

import { type Language, activeLanguage, browserLanguage, isLanguage } from './language';
import { loadGreek } from './translate';

export const LANGUAGE_STORAGE_KEY = 'stonks.language';

/**
 * The console language a person picks in Profile (REQ-QUAL-I18N-9). Like the
 * theme and the number format it is their own choice on this browser, kept
 * in localStorage; with no choice the browser's first language decides
 * (Greek for a Greek browser, else English). Sets `<html lang>` so screen
 * readers and hyphenation follow it.
 *
 * Instantiated at startup (app.config) so the choice applies before the
 * first page renders; `ready()` is the Greek catalogue's load, which the
 * startup waits for so a Greek page never paints in English first.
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

  /** Resolves once the active language's text is loaded (at once for English). */
  ready(): Promise<void> {
    return activeLanguage() === 'el' ? loadGreek().catch(() => undefined) : Promise.resolve();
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
    // A failed load leaves the English text in place; the next switch retries.
    if (language === 'el') void loadGreek().catch(() => undefined);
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
