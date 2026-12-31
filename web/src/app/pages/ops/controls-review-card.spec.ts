import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { ControlsReviewView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ADMIN } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { FirstView } from '../../shared/first-view';
import {
  ControlsReviewCard,
  bookSummary,
  limitValue,
  restoreSummary,
  tripSummary,
} from './controls-review-card';

const REVIEW: ControlsReviewView = {
  quarter: '2026-Q4',
  starts: '2026-10-01',
  ends: '2026-12-31',
  risk_enabled: true,
  limits: [
    {
      key: 'production.risk.max_weight_per_ticker',
      label: 'Most in one ticker',
      value: 0.1,
      default: 0.2,
      updated_at: '2026-11-02T10:00:00Z',
      updated_by: 'usr_admin',
      reason: 'Tighter for winter',
    },
  ],
  trips: [
    {
      id: 1,
      kind: 'drawdown',
      scope: 'portfolio',
      target: 'pf_a',
      tripped_at: '2026-11-01T00:00:00Z',
      cleared_at: null,
    },
  ],
  last_drill: null,
  drill_current: false,
  last_restore: {
    ran_at: '2026-12-06T05:00:00Z',
    ok: true,
    source: 'offsite',
    duration_seconds: 170,
    within_rto: true,
  },
  restore_current: true,
  live_books: [
    {
      portfolio_id: 'pf_live',
      name: 'Family live',
      days_observed: 20,
      orders: 12,
      rejected: 1,
      unknown: 0,
      findings: [],
    },
  ],
  signed_off: null,
  due: true,
};

describe('controls review words', () => {
  it('says Off for an empty limit and counts trips by kind', () => {
    expect(limitValue({ value: null })).toBe('Off');
    expect(limitValue({ value: 0.1 })).toBe('0.1');
    expect(tripSummary({ trips: [] })).toContain('No halt');
    expect(tripSummary(REVIEW)).toBe('1 drawdown');
  });

  it('sums up the restore test and each real-money book (REQ-OPS-XC-11)', () => {
    expect(restoreSummary({ last_restore: null }, (x) => x)).toBe('Never run.');
    expect(restoreSummary(REVIEW, () => '6 Dec')).toBe('Passed, 6 Dec, in 3 min');
    expect(bookSummary(REVIEW.live_books[0])).toBe('Orders: 12, rejected: 1');
    expect(bookSummary({ ...REVIEW.live_books[0], findings: ['2 unknown orders'] })).toBe(
      'Orders: 12, rejected: 1. 2 unknown orders',
    );
  });
});

describe('ControlsReviewCard', () => {
  let fixture: ComponentFixture<ControlsReviewCard>;
  let http: HttpTestingController;
  let el: HTMLElement;
  const wait = vi.fn();

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  beforeEach(async () => {
    wait.mockClear();
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: FirstView, useValue: { wait } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const signingIn = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(ADMIN);
    await signingIn;
    fixture = TestBed.createComponent(ControlsReviewCard);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, '/api/controls-review')).flush(REVIEW);
    await settle();
  });

  afterEach(() => http.verify());

  it('shows the checklist, the drill command and Due (PORT8)', () => {
    expect(el.textContent).toContain('Due');
    expect(el.textContent).toContain('Most in one ticker');
    expect(el.textContent).toContain('Tighter for winter');
    expect(el.textContent).toContain('1 drawdown');
    expect(el.textContent).toContain('Never run');
    expect(el.textContent).toContain('uv run stonks halts drill');
    expect(el.textContent).toContain('Restore test');
    expect(el.textContent).toContain('Family live');
  });

  it('never holds the Halts page back: a slow review must not hide a halt', () => {
    expect(wait).not.toHaveBeenCalled();
  });

  it('signs the review off with notes', async () => {
    const notes = el.querySelector<HTMLTextAreaElement>('#review-notes')!;
    notes.value = 'All fine';
    notes.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    el.querySelector<HTMLFormElement>('.review-form')!.dispatchEvent(new Event('submit'));
    const post = await nextRequest(http, '/api/controls-review/sign-off', 'POST');
    expect(post.request.body).toEqual({ notes: 'All fine' });
    post.flush({
      ...REVIEW,
      due: false,
      signed_off: {
        id: 1,
        quarter: '2026-Q4',
        signed_off_by: 'usr_admin',
        signed_off_at: '2026-12-06T10:00:00Z',
        notes: 'All fine',
      },
    });
    await settle();
    expect(el.textContent).toContain('Signed off');
    expect(el.querySelector('.review-form')).toBeNull();
  });
});
