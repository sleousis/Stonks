import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { WaitingRequestView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { AccessRequests } from './access-requests';

const VERA: WaitingRequestView = {
  id: 4,
  user_id: 'usr_9',
  display_name: 'Vera',
  sent_at: '2026-12-13T10:00:00Z',
};

describe('AccessRequests (REQ-UX-ROLE-10)', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<AccessRequests>;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: StepUpService, useValue: { ensure: () => Promise.resolve(true) } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function answerList(rows: WaitingRequestView[]) {
    (await nextRequest(http, '/api/access-requests')).flush(page(rows));
    await tick();
    fixture.detectChanges();
  }

  async function render(rows: WaitingRequestView[]) {
    fixture = TestBed.createComponent(AccessRequests);
    fixture.detectChanges();
    el = fixture.nativeElement;
    await answerList(rows);
  }

  const button = (text: string) =>
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!;

  it('shows nothing while nobody waits', async () => {
    await render([]);
    expect(el.querySelector('section')).toBeNull();
  });

  it('Make trader is the role change, and the list reads again', async () => {
    await render([VERA]);
    const confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    let changed = 0;
    fixture.componentInstance.changed.subscribe(() => (changed += 1));
    button('Make trader').click();
    const req = await nextRequest(http, '/api/auth/users/usr_9', 'PATCH');
    expect(JSON.parse(JSON.stringify(req.request.body))).toEqual({ role: 'trader' });
    expect(confirm.mock.calls[0][0].title).toBe('Make Vera a trader?');
    req.flush({});
    await tick();
    await answerList([]);
    expect(changed).toBe(1);
    expect(el.querySelector('section')).toBeNull();
  });

  it('Decline sends the reason the person reads', async () => {
    await render([VERA]);
    vi.spyOn(TestBed.inject(ConfirmService), 'confirmWithReason').mockResolvedValue(' Not yet ');
    button('Decline…').click();
    const req = await nextRequest(http, '/api/access-requests/4/decline', 'POST');
    expect(JSON.parse(JSON.stringify(req.request.body))).toEqual({ reason: 'Not yet' });
    req.flush({});
    await tick();
    await answerList([]);
    expect(el.querySelector('section')).toBeNull();
  });

  it('closing the question declines nothing', async () => {
    await render([VERA]);
    vi.spyOn(TestBed.inject(ConfirmService), 'confirmWithReason').mockResolvedValue(null);
    button('Decline…').click();
    await tick();
    expect(button('Make trader')).toBeDefined();
  });
});
