import { resource, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { tick } from '../../../../testing/http';
import { keepLatest, keepLoaded, keepRows, loadedAt } from './keep-latest';

describe('keepLatest', () => {
  it('keeps the previous value while new params load, and drops it on error', async () => {
    const page = signal(0);
    const calls: { resolve: (v: string) => void; reject: (e: unknown) => void }[] = [];
    const { res, shown } = TestBed.runInInjectionContext(() => {
      const res = resource({
        params: () => ({ page: page() }),
        loader: () =>
          new Promise<string>((resolve, reject) => {
            calls.push({ resolve, reject });
          }),
      });
      return { res, shown: keepLatest(res) };
    });
    const settle = async () => {
      TestBed.tick();
      await tick();
    };

    await settle();
    expect(shown()).toBeUndefined();
    calls.shift()!.resolve('page 0');
    await settle();
    expect(shown()).toBe('page 0');

    page.set(1);
    await settle();
    expect(res.hasValue()).toBe(false);
    expect(shown()).toBe('page 0');
    calls.shift()!.resolve('page 1');
    await settle();
    expect(shown()).toBe('page 1');

    page.set(2);
    await settle();
    calls.shift()!.reject(new Error('boom'));
    await settle();
    expect(shown()).toBeUndefined();
  });

  it('drops the old rows at once when another portfolio is picked (REQ-UX-SHELL-14)', async () => {
    const portfolio = signal('pf_1');
    const page = signal(0);
    let answer: (v: string) => void = () => undefined;
    const shown = TestBed.runInInjectionContext(() =>
      keepLatest(
        resource({
          params: () => ({ page: page(), portfolio: portfolio() }),
          loader: () => new Promise<string>((resolve) => (answer = resolve)),
        }),
        portfolio,
      ),
    );
    const settle = async () => {
      TestBed.tick();
      await tick();
    };
    await settle();
    answer('rows of pf_1');
    await settle();
    expect(shown()).toBe('rows of pf_1');
    page.set(1);
    await settle();
    expect(shown()).toBe('rows of pf_1');
    portfolio.set('pf_2');
    expect(shown()).toBeUndefined();
    await settle();
    answer('rows of pf_2');
    await settle();
    expect(shown()).toBe('rows of pf_2');
  });
});

describe('keepLoaded', () => {
  it('keeps the last value through a failed refresh, and never under another name', async () => {
    const id = signal('a');
    let fail = false;
    const { res, shown } = TestBed.runInInjectionContext(() => {
      const res = resource({
        params: () => ({ id: id() }),
        loader: async ({ params }) => {
          if (fail) throw new Error('boom');
          return `value of ${params.id}`;
        },
      });
      return { res, shown: keepLoaded(res, id) };
    });
    const settle = async () => {
      TestBed.tick();
      await tick();
      TestBed.tick();
    };
    // Nobody has read it yet: it must still be there after the failure.
    await settle();
    fail = true;
    res.reload();
    await settle();
    expect(res.error()).toBeTruthy();
    expect(shown()).toBe('value of a');
    id.set('b');
    await settle();
    expect(shown()).toBeUndefined();
  });
});

describe('keepRows and loadedAt (REQ-DATA-SURF-12)', () => {
  it('keeps rows through a failed refresh with their age, never under another filter', async () => {
    const filter = signal('a');
    let fail = false;
    const { res, shown, at } = TestBed.runInInjectionContext(() => {
      const res = resource({
        params: () => ({ filter: filter() }),
        loader: async ({ params }) => {
          if (fail) throw new Error('boom');
          return `rows of ${params.filter}`;
        },
      });
      return { res, shown: keepRows(res, filter), at: loadedAt(res) };
    });
    const settle = async () => {
      TestBed.tick();
      await tick();
      TestBed.tick();
    };
    await settle();
    const first = at();
    expect(first).not.toBeNull();

    fail = true;
    res.reload();
    await settle();
    expect(shown()).toBe('rows of a');
    expect(at()).toBe(first);

    // Another filter: the old rows stay while it loads, and go when it fails.
    filter.set('b');
    expect(shown()).toBe('rows of a');
    await settle();
    expect(res.error()).toBeTruthy();
    expect(shown()).toBeUndefined();

    fail = false;
    res.reload();
    await settle();
    expect(shown()).toBe('rows of b');
  });
});
