import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { EnvironmentInjector, createComponent, createEnvironmentInjector } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { HomeStore } from './home-store';
import { SetupCard } from './setup-card';

const VIEW = {
  steps: [
    { id: 'account', state: 'done', derived: true, optional: false },
    { id: 'portfolio', state: 'skipped', derived: false, optional: true },
    { id: 'data', state: 'todo', derived: false, optional: true },
    { id: 'follow', state: 'todo', derived: false, optional: false },
    { id: 'alerts', state: 'todo', derived: false, optional: false },
  ],
  complete: false,
  dismissed: false,
  show: true,
};

describe('SetupCard', () => {
  let http: HttpTestingController;

  /** A fresh visit: new services, the same browser storage. */
  function configure() {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting(), HomeStore],
    });
    http = TestBed.inject(HttpTestingController);
  }

  beforeEach(configure);

  async function signIn(me = TRADER) {
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush(me);
    await loading;
  }

  beforeEach(() => signIn());

  afterEach(() => http.verify());

  it('shows progress and the next step until the guide is hidden', async () => {
    const fixture = TestBed.createComponent(SetupCard);
    fixture.detectChanges();
    (await nextRequest(http, '/api/onboarding')).flush(VIEW);
    await tick();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.textContent).toContain('1 of 3 done');
    // The ticks count the same steps as the text: the optional ones are left out.
    const ticks = [...el.querySelectorAll('.ticks li')];
    expect(ticks.length).toBe(3);
    expect(ticks.filter((t) => t.getAttribute('data-state') === 'done').length).toBe(1);
    expect(el.querySelector('h2')!.textContent).toBe('Get set up');
    // The no-broker path comes first (FR-01).
    expect(el.textContent).toContain('Next: follow a strategy');
    expect(el.querySelector('a')?.getAttribute('href')).toBe('/welcome');

    [...el.querySelectorAll('button')].find((b) => b.textContent?.includes('Hide'))!.click();
    const req = await nextRequest(http, '/api/onboarding', 'PUT');
    expect(req.request.body).toEqual({ dismissed: true });
    req.flush({ ...VIEW, dismissed: true, show: false });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('section')).toBeNull();
  });

  it('leaves Today once only the optional steps are left (FR-01)', async () => {
    const fixture = TestBed.createComponent(SetupCard);
    fixture.detectChanges();
    const steps = VIEW.steps.map((s) =>
      s.id === 'follow' || s.id === 'alerts' ? { ...s, state: 'done' } : s,
    );
    (await nextRequest(http, '/api/onboarding')).flush({ ...VIEW, steps });
    await tick();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('section')).toBeNull();
  });

  it('holds its place while loading only if it showed last time', async () => {
    localStorage.removeItem(`stonks.setupShown.${TRADER.user_id}`);
    const fixture = TestBed.createComponent(SetupCard);
    fixture.detectChanges();
    // A new trader: the guide is likely, so its place is held.
    expect(fixture.nativeElement.querySelector('.reserve')).not.toBeNull();
    (await nextRequest(http, '/api/onboarding')).flush({ ...VIEW, show: false });
    await tick();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.reserve')).toBeNull();
    expect(localStorage.getItem(`stonks.setupShown.${TRADER.user_id}`)).toBe('0');

    // Next visit, with a store of its own: the guide was closed, so nothing is held.
    fixture.destroy();
    const visit = createEnvironmentInjector([HomeStore], TestBed.inject(EnvironmentInjector));
    const card = createComponent(SetupCard, { environmentInjector: visit });
    card.changeDetectorRef.detectChanges();
    const el = card.location.nativeElement as HTMLElement;
    expect(el.querySelector('.reserve')).toBeNull();
    (await nextRequest(http, '/api/onboarding')).flush({ ...VIEW, show: false });
    await tick();
    expect(el.querySelector('.reserve')).toBeNull();
    card.destroy();
    visit.destroy();
  });

  it('folds to one line once the person has a portfolio and follows a strategy (flow 1)', async () => {
    const top = TestBed.createComponent(SetupCard);
    const line = TestBed.createComponent(SetupCard);
    line.componentRef.setInput('place', 'line');
    top.detectChanges();
    line.detectChanges();
    const steps = VIEW.steps.map((s) =>
      s.id === 'portfolio' || s.id === 'follow' ? { ...s, state: 'done' } : s,
    );
    // One read for both places.
    (await nextRequest(http, '/api/onboarding')).flush({ ...VIEW, steps });
    await tick();
    top.detectChanges();
    line.detectChanges();
    expect(top.nativeElement.querySelector('section')).toBeNull();
    const link: HTMLAnchorElement = line.nativeElement.querySelector('a');
    expect(link.textContent?.replace(/\s+/g, ' ').trim()).toBe('Get set up: 2 of 3 done');
    expect(link.getAttribute('href')).toBe('/welcome');
    expect(line.nativeElement.querySelectorAll('button')).toHaveLength(0);
  });

  it('shows the full card at the top, and no line, while setup has just begun', async () => {
    const line = TestBed.createComponent(SetupCard);
    line.componentRef.setInput('place', 'line');
    line.detectChanges();
    (await nextRequest(http, '/api/onboarding')).flush(VIEW);
    await tick();
    line.detectChanges();
    expect(line.nativeElement.textContent.trim()).toBe('');
  });

  it('stays out of the way when the guide cannot load', async () => {
    const fixture = TestBed.createComponent(SetupCard);
    fixture.detectChanges();
    (await nextRequest(http, '/api/onboarding')).flush(null, {
      status: 500,
      statusText: 'Server Error',
    });
    await tick();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('section')).toBeNull();
  });
});

describe('SetupCard for a viewer', () => {
  it('shows no setup card and does not ask for the guide (flow 1)', async () => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting(), HomeStore],
    });
    const http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush({
      ...TRADER,
      role: 'viewer',
      scopes: ['read'],
    });
    await loading;
    localStorage.removeItem(`stonks.setupShown.${TRADER.user_id}`);
    const fixture = TestBed.createComponent(SetupCard);
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent.trim()).toBe('');
    http.expectNone('/api/onboarding');
    http.verify();
  });
});
