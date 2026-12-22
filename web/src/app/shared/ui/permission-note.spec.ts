import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import type { AccessRequestView, MeView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { ToastService } from '../../core/notify/toast.service';
import { ADMIN, TRADER, VIEWER, problem } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { PermissionNote } from './permission-note';

@Component({
  imports: [PermissionNote],
  template: `
    <app-permission-note permission="operations.run" action="Run it" />
    <app-permission-note permission="lab.run" />
  `,
})
class Host {}

@Component({
  imports: [PermissionNote],
  template: `<app-permission-note permission="lab.run" instead />`,
})
class InsteadHost {}

const DAY = 86_400_000;
const at = (days: number) => new Date(Date.now() + days * DAY).toISOString();

function asked(over: Partial<AccessRequestView>): AccessRequestView {
  return {
    status: 'sent',
    sent_at: at(-1),
    decided_at: null,
    reason: null,
    next_at: at(6),
    ...over,
  };
}

describe('PermissionNote', () => {
  let controller: HttpTestingController;
  let fixture: ComponentFixture<Host | InsteadHost>;

  async function render(me: MeView, host: typeof Host | typeof InsteadHost = Host) {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(me);
    await loading;
    fixture = TestBed.createComponent<Host | InsteadHost>(host);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  const notes = (el: HTMLElement) => [...el.querySelectorAll('.permission-note')];

  it('says why a trader cannot run operations, and names the hidden action', async () => {
    const el = await render(TRADER);
    expect(notes(el)).toHaveLength(1);
    expect(el.textContent?.replace(/\s+/g, ' ')).toContain('Run it: Admins only.');
    expect(el.querySelector('button')).toBeNull();
  });

  it("names the role and how to ask for it in a button's place (REQ-LAB-ROLE-12)", async () => {
    const el = await render(VIEWER, InsteadHost);
    expect(el.textContent).toContain('This needs the Trader role. Ask an admin to give it to you.');
    expect(el.querySelector('button')!.textContent).toContain('Request trader access');
  });

  it("renders nothing in a button's place for a trader", async () => {
    const el = await render(TRADER, InsteadHost);
    expect(el.querySelector('.permission-note')).toBeNull();
  });

  it('renders nothing for an admin', async () => {
    const el = await render(ADMIN);
    expect(el.querySelector('.permission-note')).toBeNull();
  });

  describe('asking for trader access (REQ-UX-ROLE-10)', () => {
    it('a viewer asks next to what a trader may do, not next to admin work', async () => {
      const el = await render(VIEWER);
      const [admins, traders] = notes(el);
      expect(admins.querySelector('button')).toBeNull();
      expect(traders.textContent).toContain('Traders and admins only.');
      traders.querySelector('button')!.click();
      (await nextRequest(controller, '/api/access-requests', 'POST')).flush(asked({}));
      await tick();
      fixture.detectChanges();
      const link = notes(el)[1].querySelector('a')!;
      expect(link.textContent).toContain('You asked for trader access');
      expect(link.getAttribute('href')).toBe('/profile#access');
      expect(notes(el)[1].querySelector('button')).toBeNull();
    });

    it('a refused request reads where things stand again', async () => {
      const el = await render(VIEWER);
      vi.spyOn(TestBed.inject(ToastService), 'error');
      notes(el)[1].querySelector('button')!.click();
      (await nextRequest(controller, '/api/access-requests', 'POST')).flush(
        problem(429, 'you can ask for trader access once a week'),
        { status: 429, statusText: 'Too Many Requests' },
      );
      (await nextRequest(controller, '/api/auth/me')).flush({
        ...VIEWER,
        access_request: asked({}),
      });
      await tick();
      fixture.detectChanges();
      expect(notes(el)[1].textContent).toContain('You asked for trader access');
    });

    it('points at the reason of a declined one, and offers to ask after a week', async () => {
      const no = { status: 'declined', decided_at: at(-1), reason: 'Not yet' } as const;
      const el = await render({ ...VIEWER, access_request: asked(no) });
      expect(notes(el)[1].querySelector('a')!.textContent).toContain('declined. See why');
      TestBed.inject(SessionService).noteAccessRequest(asked({ ...no, next_at: at(-1) }));
      fixture.detectChanges();
      expect(notes(el)[1].querySelector('button')!.textContent).toContain('Request trader access');
    });

    it('an API token has no button: asking needs a signed-in browser', async () => {
      const el = await render({ ...VIEWER, via: 'token' });
      expect(el.querySelector('button')).toBeNull();
    });
  });
});
