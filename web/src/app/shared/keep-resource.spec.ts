import { resource, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ApiError } from '../core/http/api-error';
import { autoRefresh } from './auto-refresh';
import { keeping } from './keep-resource';

const busy = () => new ApiError(503, 'Unavailable', 'Stonks is busy', [], null);

describe('keeping', () => {
  let answer: () => Promise<string[]>;
  const settle = async () => {
    TestBed.tick();
    await new Promise((r) => setTimeout(r));
    TestBed.tick();
  };

  function setup() {
    const book = signal('pf_1');
    answer = async () => ['a'];
    const list = TestBed.runInInjectionContext(() =>
      keeping(resource({ params: () => ({ book: book() }), loader: () => answer() })),
    );
    return { book, list };
  }

  it('keeps the last value when a reload fails, and says that it failed', async () => {
    const { list } = setup();
    await settle();
    expect(list.value()).toEqual(['a']);
    answer = async () => {
      throw busy();
    };
    list.reload();
    await settle();
    expect(list.hasValue()).toBe(true);
    expect(list.value()).toEqual(['a']);
    expect(list.error()).toBeUndefined();
    expect(list.refreshError()?.message).toBe('Stonks is busy');
    answer = async () => ['b'];
    list.reload();
    await settle();
    expect(list.value()).toEqual(['b']);
    expect(list.refreshError()).toBeUndefined();
  });

  it('a first read that fails is an error like any other', async () => {
    const { list } = setup();
    answer = async () => {
      throw busy();
    };
    await settle();
    expect(list.hasValue()).toBe(false);
    expect(list.error()?.message).toBe('Stonks is busy');
    expect(list.refreshError()).toBeUndefined();
  });

  it("never keeps one portfolio's value for another one", async () => {
    const { book, list } = setup();
    await settle();
    answer = async () => {
      throw busy();
    };
    book.set('pf_2');
    TestBed.tick();
    expect(list.hasValue()).toBe(false);
    await settle();
    expect(list.hasValue()).toBe(false);
    expect(list.error()).toBeDefined();
  });

  it('drops the value when Stonks refuses the read', async () => {
    const { list } = setup();
    await settle();
    answer = async () => {
      throw new ApiError(403, 'Forbidden', 'Not yours', [], 'forbidden');
    };
    list.reload();
    await settle();
    expect(list.hasValue()).toBe(false);
    expect(list.error()?.message).toBe('Not yours');
  });

  it('with `of`, stays through new params about the same thing', async () => {
    const about = signal('app.log');
    const tick = signal(0);
    answer = async () => ['line'];
    const logs = TestBed.runInInjectionContext(() =>
      keeping(
        resource({ params: () => ({ file: about(), tick: tick() }), loader: () => answer() }),
        about,
      ),
    );
    await settle();
    answer = async () => {
      throw busy();
    };
    tick.set(1);
    await settle();
    expect(logs.value()).toEqual(['line']);
    expect(logs.refreshError()).toBeDefined();
    about.set('worker.log');
    await settle();
    expect(logs.hasValue()).toBe(false);
  });

  it('autoRefresh says the page is stale and keeps the time of the last good read', async () => {
    const { list } = setup();
    const auto = TestBed.runInInjectionContext(() => autoRefresh(() => [list]));
    await settle();
    const read = auto.updatedAt();
    expect(read).not.toBeNull();
    expect(auto.stale()).toBe(false);
    answer = async () => {
      throw busy();
    };
    auto.refresh();
    await settle();
    expect(auto.stale()).toBe(true);
    expect(auto.updatedAt()).toBe(read);
  });
});
