import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { IbkrGatewayChoice } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, tick } from '../../../testing/http';
import { sessionStub } from './connections.fixtures';
import { OwnGatewayPanel } from './own-gateway-panel';

const FREE: IbkrGatewayChoice = { name: 'spare-1', mode: 'paper', yours: false };
const MINE: IbkrGatewayChoice = {
  name: 'spare-2',
  mode: 'live',
  yours: true,
  account_mask: '…4567',
};
const URL = '/api/connections/gateways';

describe('OwnGatewayPanel (REQ-EXEC-CONN-10)', () => {
  let fixture: ComponentFixture<OwnGatewayPanel>;
  let http: HttpTestingController;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  async function render(list: IbkrGatewayChoice[]): Promise<void> {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: SessionService, useValue: sessionStub(true) },
        { provide: ConfirmService, useValue: { confirm: vi.fn().mockResolvedValue(true) } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(OwnGatewayPanel);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, URL)).flush(list);
    await settle();
  }

  afterEach(() => http.verify());

  it('stays hidden with nothing to take', async () => {
    await render([]);
    expect(el.textContent?.trim()).toBe('');
  });

  it('asks for an account number and never for a login', async () => {
    await render([FREE]);
    expect(el.querySelector('input[type=password]')).toBeNull();
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    await settle();
    expect(el.querySelector('#own-account')?.getAttribute('aria-invalid')).toBe('true');
  });

  it('takes the gateway for the account and reads the list again', async () => {
    await render([FREE]);
    const changed = vi.fn();
    fixture.componentInstance.changed.subscribe(changed);
    const input = el.querySelector<HTMLInputElement>('#own-account')!;
    input.value = ' DU1234567 ';
    input.dispatchEvent(new Event('input'));
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    const sent = await nextRequest(http, URL);
    expect(sent.request.method).toBe('POST');
    expect(sent.request.body).toEqual({ gateway: 'spare-1', account_id: 'DU1234567' });
    sent.flush({ ...FREE, yours: true, account_mask: '…4567' });
    await settle();
    (await nextRequest(http, URL)).flush([{ ...FREE, yours: true, account_mask: '…4567' }]);
    await settle();
    expect(changed).toHaveBeenCalledTimes(1);
    expect(el.textContent).toContain('type your login on the server');
  });

  it('gives a gateway up', async () => {
    await render([MINE]);
    expect(el.textContent).toContain('…4567');
    el.querySelector<HTMLButtonElement>('.mine button')!.click();
    const sent = await nextRequest(http, `${URL}/spare-2`);
    expect(sent.request.method).toBe('DELETE');
    sent.flush(null, { status: 204, statusText: 'No Content' });
    await settle();
    (await nextRequest(http, URL)).flush([]);
    await settle();
    expect(el.textContent?.trim()).toBe('');
  });
});
