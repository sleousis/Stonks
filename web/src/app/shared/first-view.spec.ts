import { Component, inject, resource } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { FIRST_VIEW_MS, FirstView } from './first-view';

/** A read the test answers by hand. */
function byHand<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((yes, no) => ((resolve = yes), (reject = no)));
  return { promise, resolve, reject };
}

let own = byHand<string>();
let section = byHand<string>();

@Component({ selector: 'app-test-section', template: '{{ read.value() }}' })
class Section {
  readonly read = resource({ loader: () => section.promise });
  constructor() {
    inject(FirstView, { optional: true })?.wait(this.read);
  }
}

@Component({
  imports: [FirstView, Section],
  template: `
    <h1>{{ first.ready() ? 'ready' : 'waiting' }}</h1>
    <app-first-view #first label="Loading the page" [reads]="[read]">
      <p class="own">{{ read.hasValue() ? read.value() : 'failed' }}</p>
      <app-test-section />
    </app-first-view>
  `,
})
class Page {
  readonly read = resource({ loader: () => own.promise });
}

async function settle(fixture: ReturnType<typeof TestBed.createComponent>) {
  for (let i = 0; i < 4; i++) {
    await vi.advanceTimersByTimeAsync(0);
    fixture.detectChanges();
  }
}

describe('FirstView', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    own = byHand();
    section = byHand();
  });
  afterEach(() => vi.useRealTimers());

  async function open() {
    const fixture = TestBed.createComponent(Page);
    await settle(fixture);
    const root = fixture.nativeElement as HTMLElement;
    return {
      fixture,
      root,
      shown: () => !root.querySelector<HTMLElement>('.content')!.hidden,
      skeleton: () => root.querySelector('app-loading-state'),
    };
  }

  it('shows one skeleton until every read of the first view has answered', async () => {
    const page = await open();
    expect(page.shown()).toBe(false);
    expect(page.skeleton()!.textContent).toContain('Loading the page');
    expect(page.root.querySelector('h1')!.textContent).toBe('waiting');

    own.resolve('mine');
    await settle(page.fixture);
    expect(page.shown()).toBe(false);

    section.resolve('its own');
    await settle(page.fixture);
    expect(page.shown()).toBe(true);
    expect(page.skeleton()).toBeNull();
    expect(page.root.querySelector('h1')!.textContent).toBe('ready');
  });

  it('counts a failed read as answered, so its section can say so', async () => {
    const page = await open();
    own.reject(new Error('down'));
    section.resolve('its own');
    await settle(page.fixture);
    expect(page.shown()).toBe(true);
    expect(page.root.querySelector('.own')!.textContent).toBe('failed');
  });

  it('shows what it has when one read is slow', async () => {
    const page = await open();
    own.resolve('mine');
    await settle(page.fixture);
    await vi.advanceTimersByTimeAsync(FIRST_VIEW_MS);
    await settle(page.fixture);
    expect(page.shown()).toBe(true);
  });

  it('never goes back to the skeleton when a read starts over', async () => {
    const page = await open();
    own.resolve('mine');
    section.resolve('its own');
    await settle(page.fixture);
    own = byHand();
    page.fixture.componentInstance.read.reload();
    await settle(page.fixture);
    expect(page.shown()).toBe(true);
  });
});
