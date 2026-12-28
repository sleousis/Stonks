import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { DeliveryView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, page, tick } from '../../../testing/http';
import { DeliveryHistory } from './delivery-history';

const LIST = '/api/notifications/deliveries';
const row = (id: number, over: Partial<DeliveryView> = {}): DeliveryView => ({
  id,
  channel: 'telegram',
  category: 'price_alert',
  title: `Alert ${id}`,
  status: 'sent',
  attempts: 1,
  created_at: '2026-12-13T10:00:00Z',
  sent_at: '2026-12-13T10:00:05Z',
  ended_at: '2026-12-13T10:00:05Z',
  reason: null,
  ...over,
});

describe('DeliveryHistory (REQ-NOTIF-DELIV-14)', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<DeliveryHistory>;

  async function render(rows: DeliveryView[]): Promise<HTMLElement> {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(DeliveryHistory);
    fixture.detectChanges();
    (await nextRequest(http, LIST)).flush(page(rows));
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  afterEach(() => http.verify());

  it('shows nothing before anything was sent', async () => {
    const el = await render([]);
    expect(el.querySelector('details')).toBeNull();
  });

  it('shows each message with its channel, status, tries and reason', async () => {
    const el = await render([
      row(2, {
        channel: 'webpush',
        status: 'failed',
        attempts: 3,
        sent_at: null,
        ended_at: null,
        reason: 'The channel did not take it yet. It tries again.',
      }),
      row(1),
    ]);
    const items = el.querySelectorAll('li');
    expect(items).toHaveLength(2);
    expect(items[0].textContent).toContain('Push');
    expect(items[0].textContent).toContain('Trying again');
    expect(items[0].textContent).toContain('Tries: 3');
    expect(items[0].querySelector('.reason')?.textContent).toContain('It tries again.');
    expect(items[1].textContent).toContain('Telegram');
    expect(items[1].textContent).toContain('Delivered');
    expect(items[1].querySelector('.reason')).toBeNull();
  });

  it('shows ten, then all on request', async () => {
    const el = await render(Array.from({ length: 12 }, (_, i) => row(i + 1)));
    expect(el.querySelectorAll('li')).toHaveLength(10);
    el.querySelector<HTMLButtonElement>('details > button')!.click();
    fixture.detectChanges();
    expect(el.querySelectorAll('li')).toHaveLength(12);
  });
});
