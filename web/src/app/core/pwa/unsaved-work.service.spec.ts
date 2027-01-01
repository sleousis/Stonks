import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { UnsavedWorkService, holdUnsavedWork } from './unsaved-work.service';

const typed = signal(false);

@Component({ template: '' })
class FormPage {
  constructor() {
    holdUnsavedWork(() => typed());
  }
}

describe('UnsavedWorkService', () => {
  beforeEach(() => typed.set(false));
  afterEach(() => (document.body.innerHTML = ''));

  /** True when the browser would ask before it leaves the page. */
  function asks(): boolean {
    return !window.dispatchEvent(new Event('beforeunload', { cancelable: true }));
  }

  it('asks before a reload while a page holds typed input, and only while the page is there', () => {
    const work = TestBed.inject(UnsavedWorkService);
    const page = TestBed.createComponent(FormPage);
    expect([work.inUse(), asks()]).toEqual([false, false]);
    typed.set(true);
    expect([work.inUse(), asks()]).toEqual([true, true]);
    page.destroy();
    expect([work.inUse(), asks()]).toEqual([false, false]);
  });

  it('counts an open dialog as in use, without the question of the browser', () => {
    const work = TestBed.inject(UnsavedWorkService);
    document.body.innerHTML = '<dialog></dialog>';
    expect(work.inUse()).toBe(false);
    document.body.innerHTML = '<dialog open></dialog>';
    expect([work.inUse(), asks()]).toEqual([true, false]);
  });
});
