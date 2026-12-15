import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';

import { queryState } from './url-state';

@Component({ template: '{{ range() }}' })
class Host {
  readonly range = queryState('range', 'all', ['all', '30', '90'] as const);
}

describe('queryState (REQ-UX-NAV-12)', () => {
  async function open(url: string) {
    TestBed.configureTestingModule({
      providers: [provideRouter([{ path: 'list', component: Host }])],
    });
    const harness = await RouterTestingHarness.create();
    const host = await harness.navigateByUrl(url, Host);
    return { harness, host, router: TestBed.inject(Router) };
  }

  it('reads the view from the address, so a copied link opens the same view', async () => {
    const { host } = await open('/list?range=90');
    expect(host.range()).toBe('90');
  });

  it('falls back for a missing or unknown value', async () => {
    expect((await open('/list?range=7')).host.range()).toBe('all');
  });

  it('writes a choice to the address and keeps the other parameters', async () => {
    const { harness, host, router } = await open('/list?ticker=AAA.US');
    host.range.set('30');
    harness.detectChanges();
    await harness.fixture.whenStable();
    expect(router.url).toBe('/list?ticker=AAA.US&range=30');
    // The default leaves the address clean.
    host.range.set('all');
    harness.detectChanges();
    await harness.fixture.whenStable();
    expect(router.url).toBe('/list?ticker=AAA.US');
  });

  it('follows the address when Back or a link changes it', async () => {
    const { harness, host } = await open('/list?range=30');
    await harness.navigateByUrl('/list?range=90');
    expect(host.range()).toBe('90');
  });
});
