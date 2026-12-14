/**
 * One safe way to keep small choices in the browser's storage.
 *
 * Storage can be missing or blocked (private windows, a site policy, a full
 * quota), and a stored value can be stale or hand-edited. Every console
 * preference reads and writes through these helpers, so:
 *
 * - a read never throws and falls back on a missing, invalid or blocked value
 * - a write never throws, and removes the key when the value is the default
 * - each value goes through a `Codec`, which decodes and checks it
 *
 * Keys and stored values are part of the contract with saved browsers: keep
 * them as they are when moving a site onto these helpers.
 */

export type StorageArea = 'local' | 'session';

/** Turns a stored string into a value and back. `undefined` means invalid. */
export interface Codec<T> {
  decode(raw: string): T | undefined;
  encode(value: T): string;
}

/** The string as it is. */
export const stringCodec: Codec<string> = {
  decode: (raw) => raw,
  encode: (value) => value,
};

/**
 * A yes/no marker. `on` reads as true. With `off` given, `off` reads as false
 * and anything else is invalid (so the reader's fallback wins). Without it,
 * anything but `on` reads as false.
 */
export function flagCodec(on = '1', off?: string): Codec<boolean> {
  return {
    decode: (raw) => {
      if (raw === on) return true;
      if (off === undefined || raw === off) return false;
      return undefined;
    },
    encode: (value) => (value ? on : (off ?? '')),
  };
}

/** One of a closed set of strings. */
export function enumCodec<T extends string>(allowed: readonly T[]): Codec<T> {
  return {
    decode: (raw) => ((allowed as readonly string[]).includes(raw) ? (raw as T) : undefined),
    encode: (value) => value,
  };
}

/** A finite number. */
export const numberCodec: Codec<number> = {
  decode: (raw) => {
    if (!raw.trim()) return undefined;
    const n = Number(raw);
    return Number.isFinite(n) ? n : undefined;
  },
  encode: (value) => String(value),
};

/**
 * JSON, cleaned by `normalise`, which returns the value to use or `undefined`
 * for an invalid one. A type guard fits as `(v) => (isThing(v) ? v : undefined)`.
 * Broken JSON and a `normalise` that throws both count as invalid.
 */
export function jsonCodec<T>(normalise: (value: unknown) => T | undefined): Codec<T> {
  return {
    decode: (raw) => {
      try {
        return normalise(JSON.parse(raw));
      } catch {
        return undefined;
      }
    },
    encode: (value) => JSON.stringify(value),
  };
}

/** The storage for an area, or null when the browser has none or blocks it. */
function storage(area: StorageArea): Storage | null {
  try {
    const store = area === 'local' ? globalThis.localStorage : globalThis.sessionStorage;
    return store ?? null;
  } catch {
    return null;
  }
}

/**
 * The stored value, or `fallback` when it is missing, invalid or storage is
 * blocked. Never throws.
 */
export function readStored<T>(key: string, codec: Codec<T>, fallback: T, area?: StorageArea): T;
export function readStored<T>(
  key: string,
  codec: Codec<T>,
  fallback: null,
  area?: StorageArea,
): T | null;
export function readStored<T>(
  key: string,
  codec: Codec<T>,
  fallback: T | null,
  area: StorageArea = 'local',
): T | null {
  try {
    const raw = storage(area)?.getItem(key);
    if (raw === null || raw === undefined) return fallback;
    const value = codec.decode(raw);
    return value === undefined ? fallback : value;
  } catch {
    return fallback;
  }
}

export interface WriteOptions<T> {
  /** Remove the key instead of writing this value (the default, say). */
  removeWhen?: (value: T) => boolean;
}

/**
 * Store a value, or remove the key for `null` or when `removeWhen` matches.
 * Never throws. Returns false when storage is blocked or full, for the few
 * callers that act differently when the value did not stick.
 */
export function writeStored<T>(
  key: string,
  value: T | null,
  codec: Codec<T>,
  area: StorageArea = 'local',
  opts: WriteOptions<T> = {},
): boolean {
  try {
    const store = storage(area);
    if (!store) return false;
    if (value === null || opts.removeWhen?.(value)) store.removeItem(key);
    else store.setItem(key, codec.encode(value));
    return true;
  } catch {
    return false;
  }
}

/** Remove a key. Never throws. */
export function removeStored(key: string, area: StorageArea = 'local'): void {
  try {
    storage(area)?.removeItem(key);
  } catch {
    // Storage blocked: nothing was kept to remove.
  }
}

/**
 * Every stored string under a key prefix (a choice kept per person, say).
 * Empty when storage is blocked. Never throws.
 */
export function storedKeys(
  prefix: string,
  area: StorageArea = 'local',
): { key: string; value: string }[] {
  try {
    const store = storage(area);
    const found: { key: string; value: string }[] = [];
    for (let i = 0; store && i < store.length; i++) {
      const key = store.key(i);
      const value = key?.startsWith(prefix) ? store.getItem(key) : null;
      if (key && value !== null) found.push({ key, value });
    }
    return found;
  } catch {
    return [];
  }
}
