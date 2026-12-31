import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { LockboxCheckView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { JobsService } from '../../core/jobs/jobs.service';
import { nextRequest, tick } from '../../../testing/http';
import { FinalCheck } from './final-check';

const URL = '/api/studio/drafts/draft_abc123/lockbox';
const said = (en: string) => ({ en, el: '' });

function view(extra: Partial<LockboxCheckView> = {}): LockboxCheckView {
  return {
    can_open: true,
    waits_for: [],
    window_start: '2026-01-15',
    window_end: '2027-01-15',
    revision: 4,
    times: 0,
    times_text: said('You have not opened these months for any strategy yet.'),
    clean: true,
    unclean: [],
    opened: null,
    ...extra,
  };
}

const OPENED: LockboxCheckView['opened'] = {
  status: 'answered',
  revision: 4,
  reason: 'before the trial',
  opened_at: '2027-01-15T10:00:00Z',
  window_start: '2026-01-15',
  window_end: '2027-01-15',
  job_id: 'job_1',
  result: {
    answer: 'worse',
    headline: said('Worse than the practice years'),
    reason: said('It made clearly less.'),
    advice: said('Do not change it until this looks better.'),
    practice: {
      start: '2021-01-15',
      end: '2026-01-14',
      made: 0.42,
      worst_drop: -0.12,
      n_trades: 90,
    },
    kept_back: {
      start: '2026-01-15',
      end: '2027-01-15',
      made: -0.05,
      worst_drop: -0.18,
      n_trades: 21,
    },
  },
};

describe('FinalCheck (REQ-FLOW-HONEST-8, -9)', () => {
  let fixture: ComponentFixture<FinalCheck>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.fn>;
  let finish: (status: string) => void;

  async function settle(): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await tick(2);
      fixture.detectChanges();
    }
  }

  async function create(first: LockboxCheckView): Promise<void> {
    confirm = vi.fn().mockResolvedValue(true);
    TestBed.configureTestingModule({
      imports: [FinalCheck],
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: ConfirmService, useValue: { confirm } },
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    const finished = new Promise<{ status: string }>((done) => {
      finish = (status) => done({ status });
    });
    const jobs = TestBed.inject(JobsService);
    const real = jobs.track.bind(jobs);
    vi.spyOn(jobs, 'track').mockImplementation((id, ref) => {
      const handle = real(id, ref);
      return Object.assign(Object.create(handle) as typeof handle, { finished, jobId: id });
    });
    fixture = TestBed.createComponent(FinalCheck);
    fixture.componentRef.setInput('draftId', 'draft_abc123');
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(controller, URL)).flush(first);
    await settle();
  }

  const type = (text: string) => {
    const input = el.querySelector<HTMLInputElement>('#final-reason')!;
    input.value = text;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  };
  const send = async () => {
    el.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }));
    await settle();
  };

  it('shows nothing on a server that keeps no months back', async () => {
    await create(view({ can_open: false, waits_for: [{ code: 'off', text: said('Off.') }] }));
    expect(el.textContent?.trim()).toBe('');
  });

  it('says what is missing and leads there', async () => {
    await create(
      view({
        can_open: false,
        waits_for: [
          { code: 'hypothesis', text: said('Write down why it should work.') },
          { code: 'lab_run', text: said('Finish a Standard lab run.') },
          { code: 'seen', text: said('New months are enough from 2027-05-01.') },
        ],
      }),
    );
    const went: string[] = [];
    fixture.componentInstance.goTo.subscribe((s) => went.push(s));
    const rows = [...el.querySelectorAll('.waits li')];
    expect(rows.map((r) => r.querySelector('.what')!.textContent!.trim())).toEqual([
      'Write down why it should work.',
      'Finish a Standard lab run.',
      'New months are enough from 2027-05-01.',
    ]);
    expect(rows[2].querySelector('button')).toBeNull(); // nothing to do but wait
    rows[1].querySelector('button')!.click();
    expect(went).toEqual(['lab_run']);
    expect(el.querySelector('form')).toBeNull();
  });

  it('asks for a reason before anything else', async () => {
    await create(view());
    await send();
    expect(el.querySelector('[role="alert"]')!.textContent).toContain('Write a short reason');
    expect(el.querySelector('#final-reason')!.getAttribute('aria-invalid')).toBe('true');
    expect(confirm).not.toHaveBeenCalled();
  });

  it('opens the version it showed, once, and then answers in words first', async () => {
    await create(view());
    type('  before the trial ');
    await send();
    (await nextRequest(controller, URL)).flush(view());
    await settle();
    const asked = confirm.mock.calls[0][0];
    expect(asked.message).toContain('version 4 once');
    expect(asked.message).toContain('no second time');
    expect(asked.points).toEqual(['You have not opened these months for any strategy yet.']);
    const post = await nextRequest(controller, URL, 'POST');
    expect(post.request.body).toEqual({ revision: 4, reason: 'before the trial' });
    post.flush({ id: 'job_1', status: 'queued', created_at: '2027-01-15T10:00:00Z' });
    await settle();
    controller.match(() => true); // the job's own reads

    const answered = vi.fn();
    fixture.componentInstance.answered.subscribe(answered);
    finish('succeeded');
    await settle();
    (await nextRequest(controller, URL)).flush(
      view({ can_open: false, waits_for: [{ code: 'done', text: said('Done.') }], opened: OPENED }),
    );
    await settle();
    expect(answered).toHaveBeenCalled();
    const text = el.textContent!.replace(/\s+/g, ' ');
    expect(text.indexOf('Worse than the practice years')).toBeLessThan(text.indexOf('42'));
    expect(el.querySelector('.kept')!.textContent).toMatch(/5(\.0+)?%/);
    expect(el.querySelector('.tape')!.classList).toContain('breaking');
    expect(el.querySelector('form')).toBeNull();
    expect(text).toContain('Version 4 was checked on 2027-01-15. Your reason: before the trial');
  });

  it('does not open when the person cancels', async () => {
    await create(view());
    confirm.mockResolvedValue(false);
    type('because');
    await send();
    (await nextRequest(controller, URL)).flush(view());
    await settle();
    expect(controller.match(() => true)).toHaveLength(0);
  });

  it('marks later versions and says when it is no longer a clean check', async () => {
    await create(
      view({
        can_open: false,
        revision: 6,
        waits_for: [{ code: 'done', text: said('Done.') }],
        opened: OPENED,
        clean: false,
        unclean: [said('No longer a clean check: after 3 looks.')],
        times_text: said('You have opened some of these months 3 times.'),
      }),
    );
    expect(el.textContent).toContain('Made after you looked');
    expect(el.textContent).toContain('Every version after version 4');
    expect(el.textContent).toContain('No longer a clean check');
    expect(el.textContent).toContain('3 times');
    expect(el.querySelector('.tape')!.classList).not.toContain('breaking');
  });
});
