import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { ControlsReviewView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ADMIN } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { ControlsReviewCard, limitValue, tripSummary } from './controls-review-card';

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
});

describe('ControlsReviewCard', () => {
  let fixture: ComponentFixture<ControlsReviewCard>;
  let http: HttpTestingController;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  beforeEach(async () => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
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
