import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';

import { IdleService } from '../core/auth/idle.service';
import { SessionService } from '../core/auth/session.service';
import { IdleWarning, minutesSeconds } from './idle-warning';

describe('minutesSeconds', () => {
  it('reads as a clock', () => {
    expect(minutesSeconds(120)).toBe('2:00');
    expect(minutesSeconds(65)).toBe('1:05');
    expect(minutesSeconds(-3)).toBe('0:00');
  });
});

describe('IdleWarning', () => {
  const warning = signal(false);
  const secondsLeft = signal(119);
  let stay: ReturnType<typeof vi.fn>;
  let logout: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    stay = vi.fn().mockResolvedValue(undefined);
    logout = vi.fn().mockResolvedValue(undefined);
    warning.set(false);
    TestBed.configureTestingModule({
      providers: [
        { provide: IdleService, useValue: { warning, secondsLeft, stay } },
        { provide: SessionService, useValue: { logout } },
      ],
    });
  });

  function render() {
    const fixture = TestBed.createComponent(IdleWarning);
    fixture.detectChanges();
    return fixture;
  }

  it('shows nothing while the person is active', () => {
    const el: HTMLElement = render().nativeElement;
    expect(el.querySelector('#idle-title')).toBeNull();
  });

  it('asks "Still there?" with the time left and Stay signed in', async () => {
    const fixture = render();
    warning.set(true);
    fixture.detectChanges();
    await fixture.whenStable();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('#idle-title')?.textContent).toContain('Still there?');
    expect(el.querySelector('.left')?.textContent).toContain('1:59');
    const buttons = [...el.querySelectorAll('button')].map((b) => b.textContent?.trim());
    expect(buttons).toEqual(['Sign out', 'Stay signed in']);
    (el.querySelector('button[type=submit]') as HTMLButtonElement).click();
    expect(stay).toHaveBeenCalled();
  });

  it('Sign out signs out now', () => {
    const fixture = render();
    warning.set(true);
    fixture.detectChanges();
    (fixture.nativeElement.querySelector('button[type=button]') as HTMLButtonElement).click();
    expect(logout).toHaveBeenCalled();
  });
});
