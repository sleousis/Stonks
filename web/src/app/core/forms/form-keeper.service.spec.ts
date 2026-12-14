import { Component, DestroyRef, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl, FormGroup, ReactiveFormsModule } from '@angular/forms';
import { Router, RouterOutlet, provideRouter } from '@angular/router';

import type { MeView } from '../../api/models';
import { TRADER } from '../../../testing/auth-fixtures';
import { tick } from '../../../testing/http';
import { SessionService } from '../auth/session.service';
import { ToastService } from '../notify/toast.service';
import { FormKeeperService } from './form-keeper.service';
import { KEPT_FORM_KEY, forgetKeptForm } from './kept-form';

const sheet = signal(true);

@Component({
  imports: [ReactiveFormsModule],
  template: `
    <form [formGroup]="form">
      <input id="qty" formControlName="qty" />
      <textarea id="reason" formControlName="reason"></textarea>
      <input type="checkbox" id="ack" formControlName="ack" />
      <input type="password" id="pw" formControlName="pw" />
      <input id="api-key" formControlName="key" />
      <input id="untouched" value="default" />
    </form>
    @if (sheet()) {
      <input id="note" />
    }
  `,
})
class TicketPage {
  static last: TicketPage;
  protected readonly sheet = sheet;
  readonly form = new FormGroup({
    qty: new FormControl(''),
    reason: new FormControl(''),
    ack: new FormControl(false),
    pw: new FormControl(''),
    key: new FormControl(''),
  });
  constructor() {
    TicketPage.last = this;
  }
}

@Component({ selector: 'app-login-stub', template: 'sign in' })
class LoginStub {}

@Component({ selector: 'app-stub', imports: [RouterOutlet], template: '<router-outlet />' })
class App {}

describe('FormKeeperService (REQ-ACCT-SESS-13)', () => {
  const me = signal<MeView | null>(TRADER);
  let fixture: ComponentFixture<App>;
  let router: Router;

  const $ = <T extends HTMLElement>(id: string) =>
    (fixture.nativeElement as HTMLElement).querySelector<T>(`#${id}`)!;

  function type(id: string, value: string) {
    const el = $<HTMLInputElement>(id);
    el.value = value;
    el.dispatchEvent(new Event('input', { bubbles: true }));
  }

  async function go(url: string) {
    await router.navigateByUrl(url);
    fixture.detectChanges();
    await tick();
  }

  beforeEach(async () => {
    sessionStorage.clear();
    me.set(TRADER);
    sheet.set(true);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([
          { path: 'ticket', component: TicketPage },
          { path: 'login', component: LoginStub },
        ]),
        { provide: SessionService, useValue: { me } },
      ],
    });
    router = TestBed.inject(Router);
    fixture = TestBed.createComponent(App);
    document.body.append(fixture.nativeElement);
    TestBed.inject(FormKeeperService).watch(TestBed.inject(DestroyRef));
    await go('/ticket?side=buy');
  });

  afterEach(() => fixture.nativeElement.remove());

  async function endAndReturn(next = TRADER) {
    TestBed.inject(FormKeeperService).keep();
    me.set(null);
    await go('/login?next=%2Fticket');
    me.set(next);
  }

  it('puts a half-filled form back after sign-in, in the form itself, and says so', async () => {
    type('qty', '10');
    type('reason', 'earnings dip');
    $<HTMLInputElement>('ack').click();
    await endAndReturn();
    expect(TestBed.inject(FormKeeperService).pending()).not.toBeNull();
    await go('/ticket?side=buy');

    expect(TicketPage.last.form.getRawValue()).toEqual(
      expect.objectContaining({ qty: '10', reason: 'earnings dip', ack: true }),
    );
    expect($<HTMLInputElement>('untouched').value).toBe('default');
    expect(TestBed.inject(ToastService).toasts()[0].title).toBe('What you typed is back');
    expect(TestBed.inject(FormKeeperService).pending()).toBeNull();
    expect(sessionStorage.getItem(KEPT_FORM_KEY)).toBeNull();
  });

  it('never keeps a password or a key', async () => {
    type('pw', 'hunter2-long');
    type('api-key', 'sk-123');
    type('qty', '3');
    TestBed.inject(FormKeeperService).keep();
    const stored = sessionStorage.getItem(KEPT_FORM_KEY)!;
    expect(stored).toContain('#qty');
    expect(stored).not.toContain('hunter2');
    expect(stored).not.toContain('sk-123');
  });

  it('keeps nothing when nothing was typed', () => {
    TestBed.inject(FormKeeperService).keep();
    expect(sessionStorage.getItem(KEPT_FORM_KEY)).toBeNull();
  });

  it('waits for a part of the form that is still closed', async () => {
    type('note', 'half a thought');
    sheet.set(false);
    // The sheet closes only with the page: keep() ran while it was open.
    const keeper = TestBed.inject(FormKeeperService);
    keeper.keep();
    fixture.detectChanges();
    await go('/login');
    await go('/ticket');
    expect(keeper.pending()).not.toBeNull();
    sheet.set(true);
    fixture.detectChanges();
    await tick();
    expect($<HTMLInputElement>('note').value).toBe('half a thought');
    expect(keeper.pending()).toBeNull();
  });

  it('never shows it to another person', async () => {
    type('reason', 'private');
    await endAndReturn({ ...TRADER, user_id: 'someone-else' });
    await go('/ticket');
    expect($<HTMLTextAreaElement>('reason').value).toBe('');
    expect(sessionStorage.getItem(KEPT_FORM_KEY)).toBeNull();
  });

  it('is gone after an own sign-out', () => {
    type('reason', 'x');
    TestBed.inject(FormKeeperService).keep();
    forgetKeptForm();
    expect(sessionStorage.getItem(KEPT_FORM_KEY)).toBeNull();
  });
});
