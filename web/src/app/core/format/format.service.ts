import { Injectable, computed, signal } from '@angular/core';

import { jsonCodec, readStored, writeStored } from '../storage/stored';
import { type ActiveFormat, type DateStyle, activeFormat, browserFormat } from './format';

export const FORMAT_STORAGE_KEY = 'stonks.format';

/** The user's choice; `null` means "use the browser's". */
export interface FormatPrefs {
  locale: string | null;
  timeZone: string | null;
  dateStyle: DateStyle;
}

const DEFAULT_PREFS: FormatPrefs = { locale: null, timeZone: null, dateStyle: 'iso' };

/**
 * Locales offered in Settings. Any valid BCP 47 tag works if stored.
 * i18n-ok: each is named in its own language.
 */
export const LOCALE_OPTIONS: readonly { value: string; label: string }[] = [
  { value: 'en-US', label: 'English (United States)' },
  { value: 'en-GB', label: 'English (United Kingdom)' },
  { value: 'en-IE', label: 'English (Ireland)' },
  { value: 'en-IN', label: 'English (India)' },
  { value: 'de-DE', label: 'Deutsch (Deutschland)' },
  { value: 'de-CH', label: 'Deutsch (Schweiz)' },
  { value: 'fr-FR', label: 'Français (France)' },
  { value: 'es-ES', label: 'Español (España)' },
  { value: 'it-IT', label: 'Italiano (Italia)' },
  { value: 'nl-NL', label: 'Nederlands (Nederland)' },
  { value: 'el-GR', label: 'Ελληνικά (Ελλάδα)' },
  { value: 'ja-JP', label: '日本語 (日本)' },
];

/**
 * The one place that decides how numbers, money, percentages and dates look:
 * locale, time zone and date style. Signed in, the region format and the
 * zone kept on the account win (REQ-QUAL-I18N-4, REQ-ACCT-ID-9); otherwise
 * the choice is this browser's, kept in localStorage. It feeds the
 * `activeFormat` signal every formatter in format.ts reads, so figures
 * re-render as soon as it changes.
 *
 * Instantiated at startup (app.config) so the stored choice applies before
 * the first page renders.
 */
@Injectable({ providedIn: 'root' })
export class FormatService {
  private readonly state = signal<FormatPrefs>(readPrefs());

  readonly prefs = this.state.asReadonly();
  private readonly account = signal<string | null>(null);
  /** The signed-in account's zone, which wins over this device's. Set by TimeZoneService. */
  readonly accountZone = this.account.asReadonly();
  private readonly accountLoc = signal<string | null>(null);
  /**
   * The signed-in account's region format for figures and dates
   * (REQ-QUAL-I18N-4), which wins over this device's. Set by TimeZoneService.
   */
  readonly accountLocale = this.accountLoc.asReadonly();
  readonly active = computed<ActiveFormat>(() => {
    const format = resolve(this.state());
    return {
      ...format,
      locale: this.accountLoc() ?? format.locale,
      timeZone: this.account() ?? format.timeZone,
    };
  });
  /** The browser's defaults, for "Browser default (…)" labels. */
  readonly browser = browserFormat();

  constructor() {
    activeFormat.set(this.active());
  }

  update(change: Partial<FormatPrefs>): void {
    const next = sanitize({ ...this.state(), ...change });
    this.state.set(next);
    activeFormat.set(this.active());
    // Storage blocked: the choice still applies for this page view.
    writeStored(FORMAT_STORAGE_KEY, next, CODEC, 'local', { removeWhen: isDefault });
  }

  /** Never stored on the device: it goes with the sign-out. */
  setAccountZone(zone: string | null): void {
    this.account.set(validTimeZone(zone) ? zone : null);
    activeFormat.set(this.active());
  }

  /** Never stored on the device: it goes with the sign-out. */
  setAccountLocale(locale: string | null): void {
    this.accountLoc.set(validLocale(locale) ? locale : null);
    activeFormat.set(this.active());
  }

  reset(): void {
    this.update(DEFAULT_PREFS);
  }

  /** IANA zones the browser knows, with the browser's own zone and UTC. */
  timeZones(): string[] {
    const intl = Intl as typeof Intl & { supportedValuesOf?: (key: string) => string[] };
    const zones = new Set<string>(intl.supportedValuesOf?.('timeZone') ?? []);
    zones.add(this.browser.timeZone);
    zones.add('UTC');
    return [...zones].sort();
  }
}

function resolve(prefs: FormatPrefs): ActiveFormat {
  const browser = browserFormat();
  return {
    locale: prefs.locale ?? browser.locale,
    timeZone: prefs.timeZone ?? browser.timeZone,
    dateStyle: prefs.dateStyle,
  };
}

function isDefault(p: FormatPrefs): boolean {
  return p.locale === null && p.timeZone === null && p.dateStyle === 'iso';
}

const CODEC = jsonCodec((v) => sanitize(v as Partial<FormatPrefs>));

function readPrefs(): FormatPrefs {
  return readStored(FORMAT_STORAGE_KEY, CODEC, DEFAULT_PREFS);
}

function sanitize(p: Partial<FormatPrefs>): FormatPrefs {
  return {
    locale: validLocale(p.locale) ? p.locale : null,
    timeZone: validTimeZone(p.timeZone) ? p.timeZone : null,
    dateStyle: p.dateStyle === 'locale' ? 'locale' : 'iso',
  };
}

export function validLocale(value: unknown): value is string {
  if (typeof value !== 'string' || !value) return false;
  try {
    return Intl.NumberFormat.supportedLocalesOf([value]).length > 0;
  } catch {
    return false;
  }
}

export function validTimeZone(value: unknown): value is string {
  if (typeof value !== 'string' || !value) return false;
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: value });
    return true;
  } catch {
    return false;
  }
}
