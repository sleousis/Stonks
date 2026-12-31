import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { PublishingView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, tick } from '../../../testing/http';
import { PublishingGateCard } from './publishing-gate-card';

const OFF: PublishingView = {
  open: false,
  switch_on: false,
  blockers: [
    { code: 'legal_check', text: 'x' },
    { code: 'address', text: 'y' },
  ],
  legal_check: null,
  data_agreement: null,
  index_allowed: false,
  base_url: '',
};

describe('PublishingGateCard', () => {
  let fixture: ComponentFixture<PublishingGateCard>;
  let http: HttpTestingController;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => http.verify());

  async function settle(): Promise<void> {
    await tick();
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
  }

  async function render(view: PublishingView): Promise<void> {
    fixture = TestBed.createComponent(PublishingGateCard);
    fixture.detectChanges();
    el = fixture.nativeElement as HTMLElement;
    (await nextRequest(http, '/api/records/publishing')).flush(view);
    await settle();
  }

  const flip = () => el.querySelector<HTMLButtonElement>('[role="switch"]')!;

  it('keeps the switch off and names each missing step (REQ-LEAD-PUB-10)', async () => {
    await render(OFF);
    expect(flip().disabled).toBe(true);
    expect([...el.querySelectorAll('.waits li')]).toHaveLength(2);
    expect(el.textContent).toContain('Publishing is off');
  });

  it('says it is closed again when a later check fails while the switch is on', async () => {
    await render({ ...OFF, switch_on: true, blockers: [{ code: 'legal_check', text: 'x' }] });
    expect(el.querySelector('.waits')!.textContent).toContain('closed again');
    expect(flip().disabled).toBe(false);
  });

  it('turns on only after a question, once nothing is missing', async () => {
    await render({ ...OFF, blockers: [] });
    const ask = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    flip().click();
    const sent = await nextRequest(http, '/api/records/publishing/switch', 'PUT');
    expect(ask).toHaveBeenCalled();
    expect(sent.request.body).toEqual({ on: true });
    sent.flush({ ...OFF, blockers: [], switch_on: true, open: true });
    await settle();
    expect(flip().getAttribute('aria-checked')).toBe('true');
    expect(el.textContent).toContain('Publishing is on');
  });

  it('records an answer with its date and note, and asks for what is missing', async () => {
    await render(OFF);
    const form = el.querySelector('form')!;
    form.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
    expect(form.querySelector('[role="alert"]')!.textContent).toContain('Give the date');
    form.querySelector<HTMLInputElement>('input[value="yes"]')!.checked = true;
    form.querySelector<HTMLInputElement>('input[name="note"]')!.value = 'a letter in the safe';
    form.querySelector<HTMLInputElement>('input[name="day"]')!.value = '2027-01-11';
    form.dispatchEvent(new Event('submit'));
    const sent = await nextRequest(http, '/api/records/publishing/checks', 'POST');
    expect(sent.request.body).toEqual({
      kind: 'legal_check',
      done_on: '2027-01-11',
      passed: true,
      note: 'a letter in the safe',
    });
    sent.flush({
      ...OFF,
      blockers: [{ code: 'address', text: 'y' }],
      legal_check: {
        done_on: '2027-01-11',
        passed: true,
        note: 'a letter in the safe',
        recorded_at: '2027-01-11T10:00:00Z',
      },
    });
    await settle();
    expect(el.querySelector('.one')!.textContent).toContain('Passed');
  });
});
