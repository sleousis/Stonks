import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { RUNBOOKS } from './runbooks';
import { RunbooksPage } from './runbooks.page';

describe('RunbooksPage (REQ-EXEC-OPS-6)', () => {
  it('gives every alert section its steps and the page to act on', () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(RunbooksPage);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    for (const r of RUNBOOKS) {
      const section = el.querySelector(`section#${r.id}`)!;
      expect(section.querySelectorAll('li').length).toBe(r.steps.length);
      expect(section.querySelector('a.btn')?.getAttribute('href')).toBe(r.link);
    }
  });

  it('keeps the section when a link is parsed, as the feed does', () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const tree = TestBed.inject(Router).parseUrl('/help/runbooks?notice=7#drift');
    expect(tree.fragment).toBe('drift');
    expect(tree.queryParams).toEqual({ notice: '7' });
  });

  it('opens the order, run or stop the alert names from its section', () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(RunbooksPage);
    fixture.componentRef.setInput('halt', '12');
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const open = (id: string) => el.querySelector(`section#${id} a.btn-primary`);
    expect(open('stop-trading')?.getAttribute('href')).toBe('/ops/halts?halt=12');
    expect(open('drift')?.getAttribute('href')).toBe('/ops/halts?halt=12');
    expect(open('refused-order')).toBeNull();

    fixture.componentRef.setInput('halt', undefined);
    fixture.componentRef.setInput('order', 'c1:x');
    fixture.detectChanges();
    expect(open('refused-order')?.getAttribute('href')).toBe('/orders/c1%3Ax');
    expect(open('stop-trading')).toBeNull();

    fixture.componentRef.setInput('order', undefined);
    fixture.componentRef.setInput('tick', 't9');
    fixture.detectChanges();
    expect(open('refused-order')?.getAttribute('href')).toBe('/orders?tick=t9&status=not_filled');
  });

  it('opens nothing extra when the alert names no item', () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(RunbooksPage);
    fixture.detectChanges();
    expect((fixture.nativeElement as HTMLElement).querySelector('a.btn-primary')).toBeNull();
  });
});
