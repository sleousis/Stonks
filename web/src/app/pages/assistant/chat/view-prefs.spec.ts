import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { SessionService } from '../../../core/auth/session.service';
import { ViewPrefs } from './view-prefs';

describe('ViewPrefs', () => {
  const me = signal<{ user_id: string } | null>({ user_id: 'u1' });

  beforeEach(() => {
    localStorage.clear();
    me.set({ user_id: 'u1' });
    TestBed.configureTestingModule({ providers: [{ provide: SessionService, useValue: { me } }] });
  });

  it('defaults to verbose off and the plan open', () => {
    const p = TestBed.inject(ViewPrefs);
    expect(p.verbose()).toBe(false);
    expect(p.planOpen()).toBe(true);
  });

  it('toggles are kept per user in localStorage', () => {
    const p = TestBed.inject(ViewPrefs);
    p.toggleVerbose();
    p.togglePlan();
    expect(p.verbose()).toBe(true);
    expect(p.planOpen()).toBe(false);
    expect(JSON.parse(localStorage.getItem('stonks.assistant.view.u1')!)).toEqual({
      verbose: true,
      planOpen: false,
    });
    me.set({ user_id: 'u2' });
    expect(p.verbose()).toBe(false);
  });
});
