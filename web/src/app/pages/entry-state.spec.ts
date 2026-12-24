import { Location } from '@angular/common';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { SessionService } from '../core/auth/session.service';
import { NoAccessPage, whoMayOpen } from './no-access.page';
import { NotFoundPage } from './not-found.page';

describe('Not found and No access', () => {
  const role = signal<string | null>('trader');

  function setup(path: string) {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: Location, useValue: { path: () => path, back: vi.fn() } },
        { provide: SessionService, useValue: { role } },
      ],
    });
  }

  it('Not found shows the address and a way to Today', () => {
    setup('/strategis');
    const fixture = TestBed.createComponent(NotFoundPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('h1')?.textContent?.trim()).toBe('Page not found');
    expect(el.querySelector('.address code')?.textContent).toBe('/strategis');
    expect(el.querySelector('a.btn-primary')?.textContent?.trim()).toBe('Go to Today');
    // A fresh tab has no page in this app to go back to.
    expect(el.textContent).not.toContain('Go back');
  });

  it('No access names the role that was missing and keeps the heading', () => {
    setup('/dashboard');
    const fixture = TestBed.createComponent(NoAccessPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('h1')?.textContent?.trim()).toBe('No access');
    expect(el.querySelector('.address code')?.textContent).toBe('/dashboard');
    expect(el.textContent).toContain('You are signed in as a trader.');
    expect(el.textContent).toContain('This page is for admins.');
  });

  it('No access says nothing about a role it does not know', () => {
    role.set(null);
    setup('/dashboard');
    const fixture = TestBed.createComponent(NoAccessPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).not.toContain('signed in as');
    expect(el.textContent).toContain('Ask your admin if you need what it shows.');
    role.set('trader');
  });

  it('No access never shows its own address as the one asked for', () => {
    setup('/no-access');
    const fixture = TestBed.createComponent(NoAccessPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.address')).toBeNull();
  });

  it('No access tells an admin to reload, not to ask an admin', () => {
    role.set('admin');
    setup('/ops/health');
    const fixture = TestBed.createComponent(NoAccessPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('Reload the page');
    expect(el.textContent).not.toContain('This page is for admins.');
    expect(el.textContent).not.toContain('Ask your admin');
    role.set('trader');
  });

  it('names who may open a page from the permission a guard checked', () => {
    expect(whoMayOpen(undefined)).toBe('admins');
    expect(whoMayOpen('lab.run')).toBe('traders and admins');
    expect(whoMayOpen('data.read')).toBe('viewers, traders and admins');
    // The deputy has one page and is never named for another.
    expect(whoMayOpen('trading.stop')).toBe('traders and admins');
    expect(whoMayOpen('nonsense')).toBe('admins');
  });
});
