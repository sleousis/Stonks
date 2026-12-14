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
});
