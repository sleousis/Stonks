import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { TRADER } from '../../../testing/auth-fixtures';
import type { ConsentItem } from '../../api/account.service';
import { AuthService } from '../../api/auth.service';
import type { MeView } from '../../api/models';
import { SessionService } from '../auth/session.service';
import { activeFormat, browserFormat, formatMoney } from './format';
import { FORMAT_STORAGE_KEY, FormatService } from './format.service';
import { TimeZoneService } from './time-zone.service';

describe('TimeZoneService (REQ-ACCT-ID-9)', () => {
  const me = signal<MeView | null>(null);
  const consentDue = signal<ConsentItem[] | null>([]);
  const browser = browserFormat().timeZone;
  let chosen: string[];
  let filled: string[];
  let kept: string;
  let fails: boolean;
  let formats: (string | null)[];

  const signIn = (timezone: string | null, over: Partial<MeView> = {}) =>
    me.set({ ...TRADER, timezone, ...over });

  beforeEach(() => {
    me.set(null);
    consentDue.set([]);
    chosen = [];
    filled = [];
    kept = '';
    fails = false;
    formats = [];
    TestBed.configureTestingModule({
      providers: [
        {
          provide: SessionService,
          useValue: { me, consentDue, loadConsents: async () => consentDue() ?? [] },
        },
        {
          provide: AuthService,
          useValue: {
            setTimezone: async (timezone: string) => {
              chosen.push(timezone);
              if (fails) throw new Error('offline');
              return { timezone };
            },
            setFormat: async (number_locale: string | null) => {
              formats.push(number_locale);
              if (fails) throw new Error('offline');
              return { number_locale };
            },
            fillInTimezone: async (timezone: string) => {
              filled.push(timezone);
              if (fails) throw new Error('offline');
              return { timezone: kept || timezone };
            },
          },
        },
      ],
    });
  });

  afterEach(() => {
    localStorage.removeItem(FORMAT_STORAGE_KEY);
    activeFormat.set(browserFormat());
  });

  it('shows times in the zone on the account, not the one of this device', () => {
    signIn('Pacific/Auckland');
    TestBed.inject(TimeZoneService).followAccount();
    expect(activeFormat().timeZone).toBe('Pacific/Auckland');
    expect(filled).toEqual([]);
    // It goes with the sign-out and never stays on a shared device.
    me.set(null);
    TestBed.tick();
    expect(activeFormat().timeZone).toBe(browser);
    expect(localStorage.getItem(FORMAT_STORAGE_KEY)).toBeNull();
  });

  it('gives an account with no zone the one of this device, once', async () => {
    signIn(null);
    const service = TestBed.inject(TimeZoneService);
    service.followAccount();
    service.followAccount();
    await vi.waitFor(() => expect(filled).toEqual([browser]));
    TestBed.tick();
    await Promise.resolve();
    expect(filled).toEqual([browser]);
  });

  it('saves none for a deputy, whom the server refuses (REQ-OPS-ABS-2)', async () => {
    signIn(null, { role: 'deputy' });
    TestBed.inject(TimeZoneService).followAccount();
    await new Promise((r) => setTimeout(r));
    expect(filled).toEqual([]);
  });

  it('waits for the notices before it fills in a zone, as the server refuses any change until then', async () => {
    consentDue.set([{ kind: 'terms' } as ConsentItem]);
    signIn(null);
    TestBed.inject(TimeZoneService).followAccount();
    TestBed.tick();
    await new Promise((resolve) => setTimeout(resolve));
    expect(filled).toEqual([]);
    consentDue.set([]); // accepted
    TestBed.tick();
    await vi.waitFor(() => expect(filled).toEqual([browser]));
  });

  it('waits for a first password an admin set to be replaced (REQ-ACCT-AUTH-12)', async () => {
    signIn(null, { password_change_due: true });
    TestBed.inject(TimeZoneService).followAccount();
    TestBed.tick();
    await new Promise((resolve) => setTimeout(resolve));
    expect(filled).toEqual([]);
    signIn(null, { password_change_due: false }); // changed
    TestBed.tick();
    await vi.waitFor(() => expect(filled).toEqual([browser]));
  });

  it('follows the account when another device was first', async () => {
    kept = 'Asia/Tokyo';
    signIn(null);
    TestBed.inject(TimeZoneService).followAccount();
    await vi.waitFor(() => expect(activeFormat().timeZone).toBe('Asia/Tokyo'));
  });

  it('keeps a choice on the account, and the browser default is its zone by name', async () => {
    signIn('Asia/Tokyo');
    const service = TestBed.inject(TimeZoneService);
    service.followAccount();
    await service.choose('Europe/Athens');
    expect(activeFormat().timeZone).toBe('Europe/Athens');
    TestBed.tick(); // the same `me` again never undoes it
    expect(activeFormat().timeZone).toBe('Europe/Athens');
    await service.choose(null);
    expect(chosen).toEqual(['Europe/Athens', browser]);
  });

  it('goes back when the account could not keep the choice', async () => {
    signIn('Asia/Tokyo');
    const service = TestBed.inject(TimeZoneService);
    service.followAccount();
    fails = true;
    await expect(service.choose('Europe/Athens')).rejects.toThrow('offline');
    expect(activeFormat().timeZone).toBe('Asia/Tokyo');
  });

  it('keeps the choice on this device when signed out or on a token', async () => {
    const service = TestBed.inject(TimeZoneService);
    await service.choose('Europe/Athens');
    signIn(null, { via: 'token' });
    service.followAccount();
    expect(activeFormat().timeZone).toBe('Europe/Athens');
    expect(TestBed.inject(FormatService).prefs().timeZone).toBe('Europe/Athens');
    expect([...chosen, ...filled]).toEqual([]);
  });

  // REQ-QUAL-I18N-4: the region format for figures follows the person too.
  describe('region format', () => {
    it('formats figures in the region format on the account, in every browser', () => {
      signIn('Europe/Berlin', { number_locale: 'de-DE' });
      TestBed.inject(TimeZoneService).followAccount();
      expect(activeFormat().locale).toBe('de-DE');
      expect(formatMoney(1234.56, { currency: 'EUR' })).toBe('1.234,56\u00a0€');
      // It goes with the sign-out and never stays on a shared device.
      me.set(null);
      TestBed.tick();
      expect(activeFormat().locale).toBe(browserFormat().locale);
    });

    it('keeps a choice on the account and goes back when it could not', async () => {
      signIn('Europe/Berlin', { number_locale: null });
      const service = TestBed.inject(TimeZoneService);
      service.followAccount();
      await service.chooseLocale('fr-FR');
      expect(activeFormat().locale).toBe('fr-FR');
      TestBed.tick(); // the same `me` again never undoes it
      expect(activeFormat().locale).toBe('fr-FR');
      fails = true;
      await expect(service.chooseLocale('de-DE')).rejects.toThrow('offline');
      expect(activeFormat().locale).toBe('fr-FR');
      fails = false;
      await service.chooseLocale(null);
      expect(formats).toEqual(['fr-FR', 'de-DE', null]);
      expect(activeFormat().locale).toBe(browserFormat().locale);
      // Kept on the account only, never on this (maybe shared) device.
      expect(TestBed.inject(FormatService).prefs().locale).toBeNull();
    });

    it('goes back to the browser default over a format this browser kept from before', async () => {
      TestBed.inject(FormatService).update({ locale: 'de-CH' });
      signIn('Europe/Berlin', { number_locale: 'fr-FR' });
      const service = TestBed.inject(TimeZoneService);
      service.followAccount();
      fails = true;
      await expect(service.chooseLocale(null)).rejects.toThrow('offline');
      expect(activeFormat().locale).toBe('fr-FR');
      fails = false;
      await service.chooseLocale(null);
      expect(activeFormat().locale).toBe(browserFormat().locale);
    });

    it('keeps the choice on this device when signed out', async () => {
      const service = TestBed.inject(TimeZoneService);
      await service.chooseLocale('de-CH');
      expect(activeFormat().locale).toBe('de-CH');
      expect(TestBed.inject(FormatService).prefs().locale).toBe('de-CH');
      expect(formats).toEqual([]);
    });
  });
});
