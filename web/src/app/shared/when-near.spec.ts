import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { whenNear } from './when-near';

const ran = vi.fn();

@Component({ selector: 'app-near-probe', template: 'x' })
class Probe {
  constructor() {
    whenNear(ran);
  }
}

describe('whenNear', () => {
  beforeEach(() => ran.mockClear());
  afterEach(() => vi.unstubAllGlobals());

  it('runs once, when the component comes near the window', () => {
    let seen: (entries: { isIntersecting: boolean }[]) => void = () => undefined;
    const observe = vi.fn();
    const disconnect = vi.fn();
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        constructor(fn: typeof seen) {
          seen = fn;
        }
        observe = observe;
        disconnect = disconnect;
      },
    );
    const fixture = TestBed.createComponent(Probe);
    fixture.detectChanges();
    expect(observe).toHaveBeenCalledWith(fixture.nativeElement);
    seen([{ isIntersecting: false }]);
    expect(ran).not.toHaveBeenCalled();
    seen([{ isIntersecting: true }]);
    expect(ran).toHaveBeenCalledTimes(1);
    expect(disconnect).toHaveBeenCalled();
  });

  it('runs at once where the browser cannot tell', () => {
    vi.stubGlobal('IntersectionObserver', undefined);
    TestBed.createComponent(Probe);
    expect(ran).toHaveBeenCalledTimes(1);
  });
});
