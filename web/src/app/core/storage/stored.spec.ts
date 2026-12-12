import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  enumCodec,
  flagCodec,
  jsonCodec,
  numberCodec,
  readStored,
  removeStored,
  stringCodec,
  writeStored,
} from './stored';

const KEY = 'stonks.test.stored';

describe('stored', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });
  afterEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
    sessionStorage.clear();
  });

  describe('codecs round trip', () => {
    it('string', () => {
      writeStored(KEY, 'pf_1', stringCodec);
      expect(localStorage.getItem(KEY)).toBe('pf_1');
      expect(readStored(KEY, stringCodec, null)).toBe('pf_1');
    });

    it('flag with the default marker', () => {
      writeStored(KEY, true, flagCodec());
      expect(localStorage.getItem(KEY)).toBe('1');
      expect(readStored(KEY, flagCodec(), false)).toBe(true);
    });

    it('flag keeps each site marker', () => {
      writeStored(KEY, true, flagCodec('on'));
      expect(localStorage.getItem(KEY)).toBe('on');
      expect(readStored(KEY, flagCodec('on'), false)).toBe(true);
      writeStored(KEY, false, flagCodec('open', 'closed'));
      expect(localStorage.getItem(KEY)).toBe('closed');
      expect(readStored(KEY, flagCodec('open', 'closed'), true)).toBe(false);
    });

    it('flag without an off marker reads anything else as false', () => {
      localStorage.setItem(KEY, 'yes');
      expect(readStored(KEY, flagCodec('on'), true)).toBe(false);
    });

    it('flag with an off marker falls back on anything else', () => {
      localStorage.setItem(KEY, 'maybe');
      expect(readStored(KEY, flagCodec('1', '0'), true)).toBe(true);
      expect(readStored(KEY, flagCodec('1', '0'), false)).toBe(false);
    });

    it('enum', () => {
      const codec = enumCodec(['light', 'dark'] as const);
      writeStored(KEY, 'dark', codec);
      expect(localStorage.getItem(KEY)).toBe('dark');
      expect(readStored(KEY, codec, 'system')).toBe('dark');
    });

    it('number', () => {
      writeStored(KEY, 42.5, numberCodec);
      expect(localStorage.getItem(KEY)).toBe('42.5');
      expect(readStored(KEY, numberCodec, 0)).toBe(42.5);
    });

    it('json', () => {
      const codec = jsonCodec((v) => (Array.isArray(v) ? (v as string[]) : undefined));
      writeStored(KEY, ['a', 'b'], codec);
      expect(localStorage.getItem(KEY)).toBe('["a","b"]');
      expect(readStored(KEY, codec, [])).toEqual(['a', 'b']);
    });
  });

  describe('invalid stored values fall back', () => {
    it('missing key', () => {
      expect(readStored(KEY, stringCodec, 'none')).toBe('none');
    });

    it('enum outside the set', () => {
      localStorage.setItem(KEY, 'purple');
      expect(readStored(KEY, enumCodec(['light', 'dark']), 'system')).toBe('system');
    });

    it('number that is not one', () => {
      localStorage.setItem(KEY, 'abc');
      expect(readStored(KEY, numberCodec, 7)).toBe(7);
      localStorage.setItem(KEY, '');
      expect(readStored(KEY, numberCodec, 7)).toBe(7);
    });

    it('broken json', () => {
      localStorage.setItem(KEY, '{not json');
      expect(
        readStored(
          KEY,
          jsonCodec((v) => v as object),
          { ok: true },
        ),
      ).toEqual({ ok: true });
    });

    it('json the check refuses or throws on', () => {
      const codec = jsonCodec((v) => (Array.isArray(v) ? v : undefined));
      localStorage.setItem(KEY, '{"a":1}');
      expect(readStored(KEY, codec, [])).toEqual([]);
      const throwing = jsonCodec<string>(() => {
        throw new Error('bad');
      });
      expect(readStored(KEY, throwing, 'fallback')).toBe('fallback');
    });
  });

  describe('blocked storage never throws', () => {
    it('getItem throwing falls back', () => {
      vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
        throw new DOMException('blocked', 'SecurityError');
      });
      expect(readStored(KEY, stringCodec, 'fb')).toBe('fb');
      expect(readStored(KEY, stringCodec, 'fb', 'session')).toBe('fb');
    });

    it('setItem and removeItem throwing are swallowed', () => {
      vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
        throw new DOMException('full', 'QuotaExceededError');
      });
      vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
        throw new DOMException('blocked', 'SecurityError');
      });
      expect(writeStored(KEY, 'x', stringCodec)).toBe(false);
      expect(writeStored(KEY, null, stringCodec)).toBe(false);
      expect(() => removeStored(KEY)).not.toThrow();
    });

    it('a storage the browser does not have', () => {
      vi.stubGlobal('localStorage', undefined);
      try {
        expect(readStored(KEY, stringCodec, 'fb')).toBe('fb');
        expect(writeStored(KEY, 'x', stringCodec)).toBe(false);
        expect(() => removeStored(KEY)).not.toThrow();
      } finally {
        vi.unstubAllGlobals();
      }
    });

    it('an encoder that throws', () => {
      const cyclic: Record<string, unknown> = {};
      cyclic['self'] = cyclic;
      expect(
        writeStored(
          KEY,
          cyclic,
          jsonCodec((v) => v as Record<string, unknown>),
        ),
      ).toBe(false);
      expect(localStorage.getItem(KEY)).toBeNull();
    });
  });

  describe('removal', () => {
    it('removes on null', () => {
      localStorage.setItem(KEY, 'x');
      expect(writeStored(KEY, null, stringCodec)).toBe(true);
      expect(localStorage.getItem(KEY)).toBeNull();
    });

    it('removes when removeWhen matches', () => {
      const codec = enumCodec(['system', 'light', 'dark']);
      const opts = { removeWhen: (m: string) => m === 'system' };
      writeStored(KEY, 'dark', codec, 'local', opts);
      expect(localStorage.getItem(KEY)).toBe('dark');
      writeStored(KEY, 'system', codec, 'local', opts);
      expect(localStorage.getItem(KEY)).toBeNull();
    });

    it('removeStored drops the key', () => {
      localStorage.setItem(KEY, 'x');
      removeStored(KEY);
      expect(localStorage.getItem(KEY)).toBeNull();
    });
  });

  describe('session area', () => {
    it('reads, writes and removes in sessionStorage only', () => {
      writeStored(KEY, 'tab', stringCodec, 'session');
      expect(sessionStorage.getItem(KEY)).toBe('tab');
      expect(localStorage.getItem(KEY)).toBeNull();
      expect(readStored(KEY, stringCodec, null, 'session')).toBe('tab');
      expect(readStored(KEY, stringCodec, null)).toBeNull();
      removeStored(KEY, 'session');
      expect(sessionStorage.getItem(KEY)).toBeNull();
    });
  });
});
