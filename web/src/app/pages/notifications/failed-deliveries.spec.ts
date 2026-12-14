import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { FailedDeliveryView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ToastService } from '../../core/notify/toast.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { FailedDeliveries } from './failed-deliveries';

const LIST = '/api/notifications/failed';
const row = (id: number): FailedDeliveryView => ({
  id,
  channel: 'webpush',
  category: 'order',
  title: `Order ${id} rejected`,
  created_at: '2026-12-13T10:00:00Z',
  failed_at: '2026-12-13T11:00:00Z',
});

describe('FailedDeliveries (REQ-NOTIF-OPS-7)', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<FailedDeliveries>;

  async function render(rows: FailedDeliveryView[]): Promise<HTMLElement> {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(FailedDeliveries);
    fixture.detectChanges();
    (await nextRequest(http, LIST)).flush(page(rows));
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  afterEach(() => http.verify());

  it('shows nothing while every message arrived', async () => {
    const el = await render([]);
    expect(el.querySelector('section')).toBeNull();
  });

  it('sends one again and reads the list anew', async () => {
    const el = await render([row(1), row(2)]);
    expect(el.querySelector('li')?.textContent).toContain('Push');
    const success = vi.spyOn(TestBed.inject(ToastService), 'success');
    el.querySelector<HTMLButtonElement>('li button')!.click();
    (await nextRequest(http, `${LIST}/1/resend`, 'POST')).flush({ deliveries: 1 });
    (await nextRequest(http, LIST)).flush(page([row(2)]));
    await tick();
    fixture.detectChanges();
    expect(success).toHaveBeenCalledOnce();
    expect(el.querySelectorAll('li')).toHaveLength(1);
  });

  it('words the one a minute limit', async () => {
    const el = await render([row(1)]);
    const error = vi.spyOn(TestBed.inject(ToastService), 'error');
    el.querySelector<HTMLButtonElement>('li button')!.click();
    const req = await nextRequest(http, `${LIST}/1/resend`, 'POST');
    req.flush({ detail: 'x' }, { status: 429, statusText: 'Too Many Requests' });
    await tick();
    expect(error).toHaveBeenCalledWith('You can send one again each minute. Try again shortly.');
  });

  it('shows five until asked for all', async () => {
    const el = await render([1, 2, 3, 4, 5, 6, 7].map(row));
    expect(el.querySelectorAll('li')).toHaveLength(5);
    [...el.querySelectorAll<HTMLButtonElement>('button')].at(-1)!.click();
    fixture.detectChanges();
    expect(el.querySelectorAll('li')).toHaveLength(7);
  });
});
