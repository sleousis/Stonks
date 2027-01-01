import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { PublicFilesView, PublishingView, RecordView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, page, tick } from '../../../testing/http';
import {
  SealedRecordsCard,
  monthWords,
  readable,
  reportRows,
  reportWords,
} from './sealed-records-card';

const REPORT: RecordView['reports'][number] = {
  after_sessions: 20,
  session: '2027-02-03',
  decision: 'stop',
  reason: 'r',
  result: -0.17,
  worst_drop: 0.18,
  expected_low: -0.02,
  expected_high: 0.05,
  expected_worst_drop: 0.1,
  stop_at_drop: 0.15,
  missing: 0,
  proof_sessions: 20,
  proof_needed: null,
  created_at: '2027-02-03T22:00:00Z',
};

const RECORD: RecordView = {
  id: 'rec_1',
  portfolio_id: 'pf_b',
  name: 'House',
  start_date: '2027-01-05',
  declared_on: '2027-01-04',
  sessions: 21,
  reports_after_sessions: [20, 60, 120, 252],
  stop_at_drop: 0.15,
  progress: {
    sessions: 21,
    sessions_needed: 252,
    gaps: ['2027-01-12'],
    reconciled: 20,
    reconciled_pct: 95.24,
    reconciled_needed_pct: 99,
    months: 1,
    months_checked: 0,
    full: false,
    rebuilt: [],
  },
  broker_months: [],
  reports: [REPORT],
  timestamps: {
    on: true,
    newest_seq: 21,
    stamped_seq: 21,
    stamped_at: '2027-02-04T05:00:00Z',
    overdue: false,
    last_error: null,
  },
  publication: null,
};

const OPEN: PublishingView = {
  open: true,
  switch_on: true,
  blockers: [],
  legal_check: null,
  data_agreement: null,
  index_allowed: false,
  base_url: 'https://records.example.org',
};

const FILES: PublicFilesView = {
  label: 'Slow trend',
  files_hash: 'a'.repeat(64),
  address: 'https://records.example.org/rec_1/',
  index_shown: false,
  files: [
    {
      name: 'index.html',
      size: 2048,
      sha256: 'b',
      content: 'src:url(data:font/woff2;base64,AAAA)',
    },
  ],
};

describe('sealed record helpers', () => {
  it('lists every report the record will ever get', () => {
    expect(reportRows(RECORD).map((r) => [r.after, !!r.report])).toEqual([
      [20, true],
      [60, false],
      [120, false],
      [252, false],
    ]);
  });

  it('compares a report with its tests, and says when luck may explain it', () => {
    expect(reportWords(REPORT)).toBe('Worst drop 18.0%. Its tests gave a range of -2.0% to +5.0%.');
    expect(reportWords({ ...REPORT, decision: 'keep' })).toContain('luck from skill');
    expect(reportWords({ ...REPORT, expected_low: null })).toContain('no range');
  });

  it('names the fonts in a file instead of printing them', () => {
    expect(readable(FILES.files[0].content)).toBe('src:[font data, left out here]');
  });
});

const DEPOSIT = {
  key: 'statement:2027-01-08:750.00:USD',
  kind: 'cash_flow' as const,
  detail: 'x',
  ours: null,
  broker: 750,
  can_answer: true,
};
const DIFFERS = { month: '2027-01', status: 'differs' as const, differences: [DEPOSIT] };

describe('SealedRecordsCard', () => {
  let fixture: ComponentFixture<SealedRecordsCard>;
  let http: HttpTestingController;
  let el: HTMLElement;
  const confirm = vi.fn();
  let can: { mockReturnValue(value: boolean): unknown };
  const note = (permission: string) =>
    TestBed.inject(SessionService).can(permission as 'records.publish') ? null : 'Traders only.';

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    can = vi.spyOn(TestBed.inject(SessionService), 'can').mockReturnValue(true);
    vi.spyOn(TestBed.inject(SessionService), 'whyNot').mockImplementation(note);
    vi.spyOn(TestBed.inject(SessionService), 'howToGet').mockImplementation(note);
    confirm.mockReset().mockResolvedValue(true);
    vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockImplementation(confirm);
  });

  afterEach(() => http.verify());

  async function settle(): Promise<void> {
    await tick();
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
  }

  async function render(records: RecordView[], gate: PublishingView = OPEN): Promise<void> {
    fixture = TestBed.createComponent(SealedRecordsCard);
    fixture.componentRef.setInput('portfolioId', 'pf_b');
    fixture.detectChanges();
    el = fixture.nativeElement as HTMLElement;
    (await nextRequest(http, '/api/portfolios/pf_b/records')).flush(page(records));
    await settle();
    if (records.length) (await nextRequest(http, '/api/records/publishing')).flush(gate);
    await settle();
  }

  function button(text: string): HTMLButtonElement | undefined {
    return [...el.querySelectorAll('button')].find((b) => b.textContent!.trim() === text);
  }

  async function look(): Promise<void> {
    const label = el.querySelector<HTMLInputElement>('#label-rec_1')!;
    label.value = 'Slow trend';
    label.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    const asked = await nextRequest(http, '/api/records/rec_1/public-files');
    expect(asked.request.urlWithParams).toContain('label=Slow');
    asked.flush(FILES);
    await settle();
  }

  it('shows nothing for a portfolio without a record', async () => {
    await render([]);
    expect(el.textContent!.trim()).toBe('');
  });

  it('shows how far the year is, what is missing and what its reports said', async () => {
    await render([RECORD]);
    expect(el.querySelector('[role="progressbar"]')!.getAttribute('aria-valuenow')).toBe('21');
    expect(el.querySelector('.facts')!.textContent).toContain('95.2%');
    expect(el.querySelector('[data-after="20"]')!.textContent).toContain('Stop, says its rule');
    expect(el.querySelector('[data-after="60"]')!.textContent).toContain('Not yet');
    expect(el.textContent).toContain('Only you see it');
  });

  it('names the sessions missing and the ones rebuilt after a restore (REQ-LEAD-SEAL-6)', async () => {
    const rebuilt = [{ session: '2027-01-13', rebuilt_on: '2027-01-20' }];
    await render([{ ...RECORD, progress: { ...RECORD.progress, rebuilt } }]);
    expect(el.querySelector('.facts')!.textContent).toContain('2027-01-12');
    expect(el.querySelector('[data-testid="rebuilt"]')!.textContent).toContain('rebuilt on');
  });

  it('marks each month against the statement, and takes an answer (REQ-LEAD-SEAL-7)', async () => {
    expect(monthWords({ ...DIFFERS, status: 'waiting', differences: [] })).toContain('Waiting');
    expect(monthWords({ ...DIFFERS, status: 'no_statement', differences: [] })).toContain('No st');
    await render([{ ...RECORD, broker_months: [DIFFERS] }]);
    const month = () => el.querySelector('[data-month="2027-01"]')!;
    expect(month().textContent).toContain('1 item differs from the broker');
    expect(month().textContent).toContain('Stonks has nothing, the broker has 750');
    confirm.mockResolvedValueOnce(false);
    button('Not from this portfolio')!.click();
    await settle();
    button('Not from this portfolio')!.click();
    const sent = await nextRequest(http, '/api/records/rec_1/broker-months/not-mine', 'POST');
    expect(sent.request.body).toEqual({ month: '2027-01', key: DEPOSIT.key });
    const checked = { month: '2027-01', status: 'checked' as const, differences: [] };
    sent.flush({ ...RECORD, broker_months: [checked] });
    await settle();
    expect(month().textContent).toContain('Checked against the broker');
    expect(button('Not from this portfolio')).toBeUndefined();
  });

  it('publishes only the files the person saw, ticked and confirmed (REQ-LEAD-PUB-1)', async () => {
    await render([RECORD]);
    expect(button('Publish these files')).toBeUndefined();
    await look();
    expect(el.querySelector('.files')!.textContent).toContain('index.html');
    const publish = button('Publish these files')!;
    expect(publish.disabled).toBe(true);
    const tickBox = el.querySelector<HTMLInputElement>('.files input[type="checkbox"]')!;
    tickBox.checked = true;
    tickBox.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(publish.disabled).toBe(false);
    publish.click();
    const sent = await nextRequest(http, '/api/records/rec_1/publish', 'POST');
    expect(sent.request.body).toEqual({ label: 'Slow trend', files_hash: FILES.files_hash });
    sent.flush({
      ...RECORD,
      publication: {
        public: true,
        label: 'Slow trend',
        address: FILES.address,
        changed_at: '2027-02-04T06:00:00Z',
        updated_at: '2027-02-04T06:00:00Z',
      },
    });
    await settle();
    expect(el.querySelector(`a[href="${FILES.address}"]`)).toBeTruthy();
    expect(button('Withdraw it')).toBeTruthy();
    expect(el.querySelector('[data-testid="updated"]')!.textContent).toContain('each month');
    const asked = confirm.mock.calls[0][0] as { points: string[] };
    expect(asked.points.join(' ')).toContain('also when the result is bad');
    expect(el.querySelector('.files')).toBeNull();
  });

  it('drops the files when the label changes, so they are looked at again', async () => {
    await render([RECORD]);
    await look();
    const label = el.querySelector<HTMLInputElement>('#label-rec_1')!;
    label.value = 'Other';
    label.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(el.querySelector('.files')).toBeNull();
    expect(button('Publish these files')).toBeUndefined();
  });

  it('says what keeps publishing off, and offers no publish button', async () => {
    await render([RECORD], {
      ...OPEN,
      open: false,
      switch_on: false,
      blockers: [{ code: 'legal_check', text: 'x' }],
    });
    await look();
    expect(el.querySelector('.closed')!.textContent).toContain('No passed legal check');
    expect(button('Publish these files')).toBeUndefined();
  });

  it('says when it cannot tell whether publishing is on, and asks again', async () => {
    fixture = TestBed.createComponent(SealedRecordsCard);
    fixture.componentRef.setInput('portfolioId', 'pf_b');
    fixture.detectChanges();
    el = fixture.nativeElement as HTMLElement;
    (await nextRequest(http, '/api/portfolios/pf_b/records')).flush(page([RECORD]));
    await settle();
    (await nextRequest(http, '/api/records/publishing')).flush(
      { type: 'about:blank', title: 'Error', status: 500, detail: 'x' },
      { status: 500, statusText: 'Server Error' },
    );
    await settle();
    await look();
    expect(el.querySelector('.files app-error-state')).toBeTruthy();
    expect(button('Publish these files')).toBeUndefined();
    el.querySelector<HTMLButtonElement>('.files app-error-state button')!.click();
    fixture.detectChanges();
    (await nextRequest(http, '/api/records/publishing')).flush(OPEN);
    await settle();
    expect(el.querySelector('.files app-error-state')).toBeNull();
    expect(button('Publish these files')).toBeTruthy();
  });

  it('tells someone who may not publish which role it needs (REQ-UX-ROLE-10)', async () => {
    can.mockReturnValue(false);
    const shown = {
      public: true,
      label: 'x',
      address: 'https://r.example.org/',
      changed_at: 'x',
      updated_at: 'x',
    };
    await render([{ ...RECORD, publication: shown }]);
    await look();
    expect(el.querySelector('.files input[type="checkbox"]')).toBeNull();
    expect(el.querySelector('.files .permission-note')!.textContent).toContain('Traders only.');
    expect(button('Withdraw it')!.disabled).toBe(true);
    expect(el.querySelector<HTMLButtonElement>('[role="switch"]')!.disabled).toBe(true);
  });

  it('withdraws after a question, and does nothing when the person says no', async () => {
    const shown = {
      public: true,
      label: 'x',
      address: 'https://r.example.org/',
      changed_at: 'x',
      updated_at: 'x',
    };
    await render([{ ...RECORD, publication: shown }]);
    confirm.mockResolvedValueOnce(false);
    button('Withdraw it')!.click();
    await settle();
    button('Withdraw it')!.click();
    (await nextRequest(http, '/api/records/rec_1/withdraw', 'POST')).flush({
      ...RECORD,
      publication: { ...shown, public: false },
    });
    await settle();
    expect(el.textContent).toContain('the word Withdrawn');
  });

  it('says why a publish was refused, by the button and not by the label', async () => {
    await render([RECORD]);
    await look();
    const tickBox = el.querySelector<HTMLInputElement>('.files input[type="checkbox"]')!;
    tickBox.checked = true;
    tickBox.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    button('Publish these files')!.click();
    (await nextRequest(http, '/api/records/rec_1/publish', 'POST')).flush(
      { type: 'about:blank', title: 'Conflict', status: 409, detail: 'the files changed' },
      { status: 409, statusText: 'Conflict' },
    );
    await settle();
    expect(el.querySelector('#label-rec_1')!.getAttribute('aria-invalid')).toBeNull();
    expect(el.querySelector('p.error[role="alert"]')).toBeTruthy();
  });

  it('says why a label was refused, beside the label', async () => {
    await render([RECORD]);
    const label = el.querySelector<HTMLInputElement>('#label-rec_1')!;
    label.value = 'EUR 5,000';
    label.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    (await nextRequest(http, '/api/records/rec_1/public-files')).flush(
      { type: 'about:blank', title: 'Invalid', status: 422, detail: 'the label holds an amount' },
      { status: 422, statusText: 'Unprocessable' },
    );
    await settle();
    expect(label.getAttribute('aria-invalid')).toBe('true');
    expect(el.querySelector('.label-form .error')!.textContent!.trim()).not.toBe('');
  });
});
