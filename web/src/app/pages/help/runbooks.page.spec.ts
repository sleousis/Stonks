import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { SessionService } from '../../core/auth/session.service';
import { RUNBOOKS } from './runbooks';
import { RunbooksPage } from './runbooks.page';

function setUp(admin = false) {
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      { provide: SessionService, useValue: { isAdmin: signal(admin) } },
    ],
  });
}

describe('RunbooksPage (REQ-EXEC-OPS-6)', () => {
  it('gives every alert section its steps and the page to act on', () => {
    setUp();
    const fixture = TestBed.createComponent(RunbooksPage);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    for (const r of RUNBOOKS) {
      const section = el.querySelector(`section#${r.id}`)!;
      expect(section.querySelectorAll('li').length).toBe(r.steps.length);
      expect(section.querySelector('a.btn')?.getAttribute('href')).toBe(r.link);
    }
  });

  it('leads only an admin to Health, a page only admins can open', () => {
    expect(RUNBOOKS.map((r) => r.link)).not.toContain('/health');
    setUp(true);
    const fixture = TestBed.createComponent(RunbooksPage);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    for (const r of RUNBOOKS) {
      const link = el.querySelector(`section#${r.id} a.btn`)?.getAttribute('href');
      expect(link).toBe(r.admin?.link ?? r.link);
    }
    expect(el.querySelector('section#broker-outage a.btn')?.getAttribute('href')).toBe('/health');
  });

  it('keeps the section when a link is parsed, as the feed does', () => {
    setUp();
    const tree = TestBed.inject(Router).parseUrl('/help/runbooks?notice=7#drift');
    expect(tree.fragment).toBe('drift');
    expect(tree.queryParams).toEqual({ notice: '7' });
  });

  it('opens the order, run, stop or portfolio the alert names from its section', () => {
    setUp();
    const fixture = TestBed.createComponent(RunbooksPage);
    fixture.componentRef.setInput('halt', '12');
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const open = (id: string) => el.querySelector(`section#${id} a.btn-primary`);
    expect(open('stop-trading')?.getAttribute('href')).toBe('/ops/halts?halt=12');
    expect(open('drift')?.getAttribute('href')).toBe('/ops/halts?halt=12');
    expect(open('refused-order')).toBeNull();

    fixture.componentRef.setInput('halt', undefined);
    fixture.componentRef.setInput('order', 'c1/x');
    fixture.detectChanges();
    expect(open('refused-order')?.getAttribute('href')).toBe('/orders/c1%2Fx');
    expect(open('stuck-order')?.getAttribute('href')).toBe('/orders/c1%2Fx');
    expect(open('stop-trading')).toBeNull();

    fixture.componentRef.setInput('order', undefined);
    fixture.componentRef.setInput('tick', 't9');
    fixture.detectChanges();
    expect(open('refused-order')?.getAttribute('href')).toBe('/orders?tick=t9&status=not_filled');

    fixture.componentRef.setInput('tick', undefined);
    fixture.componentRef.setInput('portfolio', 'pf_1');
    fixture.detectChanges();
    expect(open('broker-outage')?.getAttribute('href')).toBe('/going-live?portfolio=pf_1');
    expect(open('gateway-login')?.getAttribute('href')).toBe('/going-live?portfolio=pf_1');
    expect(open('refused-order')).toBeNull();
  });

  it('opens nothing extra when the alert names no item', () => {
    setUp();
    const fixture = TestBed.createComponent(RunbooksPage);
    fixture.detectChanges();
    expect((fixture.nativeElement as HTMLElement).querySelector('a.btn-primary')).toBeNull();
  });
});
