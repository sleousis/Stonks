import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';

import { AddressWriter, pageNumber, queryPage, queryState } from './url-state';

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

@Component({ template: '{{ offset() }} {{ status() }}' })
class Paged {
  readonly status = queryState('status', 'all', ['all', 'open'] as const);
  readonly portfolio = signal<string | null>(null);
  readonly settled = signal(false);
  readonly offset = queryPage(
    'page',
    25,
    () => [this.status(), this.portfolio()],
    () => this.settled(),
  );
}

describe('queryPage (REQ-UX-NAV-12)', () => {
  async function open(url: string) {
    TestBed.configureTestingModule({
      providers: [provideRouter([{ path: 'list', component: Paged }])],
    });
    const harness = await RouterTestingHarness.create();
    const host = await harness.navigateByUrl(url, Paged);
    const settle = async () => {
      harness.detectChanges();
      await harness.fixture.whenStable();
    };
    return { host, settle, router: TestBed.inject(Router) };
  }

  it('opens the page a link names and writes the next one', async () => {
    const { host, settle, router } = await open('/list?page=3');
    expect(host.offset()).toBe(50);
    host.offset.set(75);
    await settle();
    expect(router.url).toBe('/list?page=4');
    host.offset.set(0);
    await settle();
    expect(router.url).toBe('/list');
  });

  it('keeps the page while the portfolio list loads, and starts again on a new filter', async () => {
    const { host, settle, router } = await open('/list?page=3');
    host.portfolio.set('pf_1');
    host.settled.set(true);
    await settle();
    expect(host.offset()).toBe(50);
    host.portfolio.set('pf_2');
    await settle();
    expect(host.offset()).toBe(0);
    expect(router.url).toBe('/list');
  });

  it('writes a filter and the page it resets together', async () => {
    const { host, settle, router } = await open('/list?page=3');
    host.settled.set(true);
    await settle();
    host.status.set('open');
    await settle();
    expect(router.url).toBe('/list?status=open');
  });

  it('takes a nonsense page for page one', () => {
    for (const raw of [null, '', '0', '-2', '1.5', 'x', '99999999'])
      expect(pageNumber(raw)).toBe(1);
    expect(pageNumber('12')).toBe(12);
  });
});

describe('AddressWriter', () => {
  it('sends choices made while an earlier one is still on its way', async () => {
    TestBed.configureTestingModule({
      providers: [provideRouter([{ path: 'list', component: Host }])],
    });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/list?ticker=AAA.US', Host);
    const router = TestBed.inject(Router);
    const writer = TestBed.inject(AddressWriter);
    const route = router.routerState.root.firstChild!;
    writer.set(route, { a: '1' });
    await Promise.resolve();
    writer.set(route, { b: '2' });
    await harness.fixture.whenStable();
    expect(router.url).toBe('/list?ticker=AAA.US&a=1&b=2');
  });
});
