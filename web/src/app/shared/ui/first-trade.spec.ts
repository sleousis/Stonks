import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { SessionService } from '../../core/auth/session.service';
import { FirstTrade } from './first-trade';
import { NoBook } from './no-book';

function session(canManage: boolean) {
  return {
    me: signal(null),
    can: () => canManage,
    whyNot: () => (canManage ? null : 'Traders only.'),
  };
}

function links(component: typeof FirstTrade | typeof NoBook, canManage: boolean, inputs = {}) {
  TestBed.configureTestingModule({
    providers: [provideRouter([]), { provide: SessionService, useValue: session(canManage) }],
  });
  const fixture = TestBed.createComponent<FirstTrade | NoBook>(component);
  for (const [k, v] of Object.entries(inputs)) fixture.componentRef.setInput(k, v);
  fixture.detectChanges();
  const el = fixture.nativeElement as HTMLElement;
  return [...el.querySelectorAll('a')].map((a) => a.getAttribute('href'));
}

describe('FirstTrade (REQ-BOOKS-JRN-27)', () => {
  it('names the three ways to a first trade', () => {
    expect(links(FirstTrade, true, { message: 'x' })).toEqual([
      '/strategies',
      '/orders/new',
      '/connections/import',
    ]);
  });

  it('offers a viewer only what a viewer may do', () => {
    expect(links(FirstTrade, false, { message: 'x' })).toEqual(['/strategies']);
  });

  it('says which role places an order (REQ-UX-ROLE-10)', () => {
    links(FirstTrade, false, { message: 'x' });
    const note = document.querySelector('.permission-note');
    expect(note?.textContent).toContain('Place an order');
    expect(note?.textContent).toContain('Traders only.');
  });
});

describe('NoBook on a books page (REQ-BOOKS-ROLE-1)', () => {
  it('links to a portfolio and to a CSV import', () => {
    expect(links(NoBook, true, { importCsv: true })).toEqual([
      '/welcome?step=portfolio',
      '/connections/import',
    ]);
  });

  it('leaves the import out for a viewer, and on other pages', () => {
    expect(links(NoBook, false, { importCsv: true })).toEqual(['/welcome?step=portfolio']);
    TestBed.resetTestingModule();
    expect(links(NoBook, true)).toEqual(['/welcome?step=portfolio']);
  });
});
