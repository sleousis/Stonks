import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import type { MeView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { ADMIN, TRADER } from '../../../testing/auth-fixtures';
import { nextRequest } from '../../../testing/http';
import { PermissionNote } from './permission-note';

@Component({
  imports: [PermissionNote],
  template: `<app-permission-note permission="operations.run" />`,
})
class Host {}

@Component({
  imports: [PermissionNote],
  template: `<app-permission-note permission="lab.run" instead />`,
})
class InsteadHost {}

describe('PermissionNote', () => {
  async function render(me: MeView, host: typeof Host | typeof InsteadHost = Host) {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    const controller = TestBed.inject(HttpTestingController);
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(me);
    await loading;
    const fixture = TestBed.createComponent<Host | InsteadHost>(host);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('says why a trader cannot run operations', async () => {
    const el = await render(TRADER);
    expect(el.textContent).toContain('Admins only.');
  });

  it("names the role and how to ask for it in a button's place (REQ-LAB-ROLE-12)", async () => {
    const el = await render({ ...TRADER, role: 'viewer', scopes: ['read'] }, InsteadHost);
    expect(el.textContent).toContain('This needs the Trader role. Ask an admin to give it to you.');
  });

  it("renders nothing in a button's place for a trader", async () => {
    const el = await render(TRADER, InsteadHost);
    expect(el.querySelector('.permission-note')).toBeNull();
  });

  it('renders nothing for an admin', async () => {
    const el = await render(ADMIN);
    expect(el.querySelector('.permission-note')).toBeNull();
  });
});
