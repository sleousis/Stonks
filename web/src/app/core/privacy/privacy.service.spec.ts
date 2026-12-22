import { TestBed } from '@angular/core/testing';

import { MONEY_MASK, formatMoney, formatPercent, moneyHidden } from '../format/format';
import { PRIVACY_STORAGE_KEY, PrivacyService } from './privacy.service';

describe('PrivacyService', () => {
  beforeEach(() => {
    localStorage.clear();
    moneyHidden.set(false);
    delete document.documentElement.dataset['privacy'];
  });

  afterEach(() => {
    localStorage.clear();
    moneyHidden.set(false);
    delete document.documentElement.dataset['privacy'];
  });

  it('hides money amounts but keeps percentages', () => {
    const svc = TestBed.inject(PrivacyService);
    expect(svc.hidden()).toBe(false);
    expect(formatMoney(1234.5, { currency: 'USD' })).not.toBe(MONEY_MASK);
    svc.toggle();
    expect(svc.hidden()).toBe(true);
    expect(formatMoney(1234.5, { currency: 'USD' })).toBe(MONEY_MASK);
    expect(formatMoney(-3, { currency: 'USD', signed: true })).toBe(MONEY_MASK);
    expect(formatMoney(null, { currency: 'USD' })).toBe('–');
    expect(formatPercent(0.0123)).toContain('1.23');
    expect(document.documentElement.dataset['privacy']).toBe('on');
  });

  it('remembers the choice on this device only', () => {
    TestBed.inject(PrivacyService).set(true);
    expect(localStorage.getItem(PRIVACY_STORAGE_KEY)).toBe('on');
    TestBed.inject(PrivacyService).set(false);
    expect(localStorage.getItem(PRIVACY_STORAGE_KEY)).toBeNull();
    expect(document.documentElement.dataset['privacy']).toBeUndefined();
  });

  it('starts hidden when the device asked for it before', () => {
    localStorage.setItem(PRIVACY_STORAGE_KEY, 'on');
    const svc = TestBed.inject(PrivacyService);
    expect(svc.hidden()).toBe(true);
    expect(moneyHidden()).toBe(true);
  });

  describe('in the background (REQ-UX-SEC-5)', () => {
    const root = document.documentElement;
    const show = (state: DocumentVisibilityState) => {
      vi.spyOn(document, 'visibilityState', 'get').mockReturnValue(state);
      document.dispatchEvent(new Event('visibilitychange'));
    };

    afterEach(() => vi.restoreAllMocks());

    it('empties the page while hidden, and shows it on return', () => {
      TestBed.inject(PrivacyService).set(true);
      show('hidden');
      expect(root.dataset['covered']).toBe('');
      show('visible');
      expect(root.dataset['covered']).toBeUndefined();
    });

    it('leaves the page alone while amounts show', () => {
      TestBed.inject(PrivacyService);
      show('hidden');
      expect(root.dataset['covered']).toBeUndefined();
    });

    it('covers on losing focus on a touch screen', () => {
      const original = window.matchMedia;
      window.matchMedia = ((query: string) => ({
        matches: query.includes('coarse'),
      })) as unknown as typeof window.matchMedia;
      try {
        TestBed.inject(PrivacyService).set(true);
      } finally {
        window.matchMedia = original;
      }
      const focus = vi.spyOn(document, 'hasFocus').mockReturnValue(false);
      show('visible');
      window.dispatchEvent(new Event('blur'));
      expect(root.dataset['covered']).toBe('');
      focus.mockReturnValue(true);
      window.dispatchEvent(new Event('focus'));
      expect(root.dataset['covered']).toBeUndefined();
    });
  });

  it('shows money again when its injector is destroyed', () => {
    // moneyHidden lives at module level, so it outlives the injector. Specs
    // share modules (Vitest runs them unisolated), and a mask left on here
    // turned money into dots in whichever spec ran next on the same worker.
    TestBed.inject(PrivacyService).set(true);
    expect(moneyHidden()).toBe(true);
    TestBed.resetTestingModule();
    expect(moneyHidden()).toBe(false);
    expect(document.documentElement.dataset['privacy']).toBeUndefined();
    expect(formatMoney(1234.5, { currency: 'USD' })).not.toBe(MONEY_MASK);
  });
});
