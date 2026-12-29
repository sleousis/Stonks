import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { AssistantStreamEvent, Notice } from '../../../api/assistant-events';
import { announcementFor } from './announcer';
import { initialState, reduce } from './chat-state';
import { jobReportLine, jobReportWords } from './job-report';
import { NoticeLine } from './notice-line';

function notice(data: Notice['data']): Notice {
  return { kind: 'job_finished', messageId: 4, data: { jobId: 'job_1', ...data } };
}

const PASSED = notice({
  jobKind: 'lab_run',
  status: 'succeeded',
  subject: 'Momentum',
  outcome: 'survived',
  count: 0,
  total: 0,
});

function mount(n: Notice): HTMLElement {
  TestBed.configureTestingModule({ providers: [provideRouter([])] });
  const f = TestBed.createComponent(NoticeLine);
  f.componentRef.setInput('notice', n);
  f.detectChanges();
  return f.nativeElement as HTMLElement;
}

describe('JobReport', () => {
  it('CHAT-FAIL-37: says what ran, the verdict in words and links to the result', () => {
    const el = mount(PASSED);
    expect(el.textContent).toContain('Lab run, Momentum');
    expect(el.textContent).toContain('Finished');
    expect(el.textContent).toContain('The strategy survived the robustness tests.');
    const a = el.querySelector('a');
    expect(a?.getAttribute('href')).toBe('/lab?job=job_1');
    expect(a?.textContent).toContain('Open the result');
  });

  it('CHAT-FAIL-37: a failed job shows its reason and opens the job', () => {
    const el = mount(
      notice({ jobKind: 'ingest', status: 'failed', error: 'The data source is down.' }),
    );
    expect(el.textContent).toContain('Failed');
    expect(el.textContent).toContain('The data source is down.');
    expect(el.textContent).not.toContain('Finished');
    expect(el.querySelector('a')?.getAttribute('href')).toBe('/ops/jobs?job=job_1');
    expect(el.querySelector('.failed')).not.toBeNull();
  });

  it('counts what survived, moved or could not be updated', () => {
    const body = (outcome: string) =>
      jobReportWords(
        notice({ jobKind: 'lab_sweep', status: 'succeeded', outcome, count: 2, total: 6 }),
      ).body;
    expect(body('sweep')).toContain('2 of 6');
    expect(body('moved')).toContain('2 of 6');
    expect(body('partial')).toContain('2 of 6');
    expect(body('incomplete')).toContain('Not all of it worked');
    expect(body('not_survived')).toContain('did not survive');
    expect(body('unjudged')).toContain('too few trades');
    expect(body('untested')).toContain('does not show');
    // a code from a newer server still reads as a finished job
    expect(body('something_new')).toBe('The result is ready.');
  });

  it('a stop without a reason still says so', () => {
    const w = jobReportWords(notice({ jobKind: 'backtest', status: 'interrupted' }));
    expect(w.state).toBe('Interrupted');
    expect(w.body).toBe('It stopped before the end.');
  });

  it('CHAT-A11Y-5: the status region says it once, when it arrives', () => {
    const s = initialState('c1');
    const event = {
      type: 'CUSTOM',
      name: 'stonks.notice',
      seq: 9,
      timestamp: 1,
      value: PASSED,
    } as AssistantStreamEvent;
    expect(announcementFor(event, s, s)).toBe(jobReportLine(PASSED));
    const other = { ...event, value: { kind: 'disclaimer', data: {} } } as AssistantStreamEvent;
    expect(announcementFor(other, s, s)).toBeNull();
  });

  it('CHAT-FAIL-37: a job shows once when the stored answer already holds it', () => {
    const event = {
      type: 'CUSTOM',
      name: 'stonks.notice',
      seq: 9,
      timestamp: 1,
      value: PASSED,
    } as AssistantStreamEvent;
    const once = reduce(initialState('c1'), event);
    const twice = reduce(once, { ...event, seq: 10 } as AssistantStreamEvent);
    expect(once.notices).toHaveLength(1);
    expect(twice.notices).toHaveLength(1);
    const other = { ...PASSED, data: { ...PASSED.data, jobId: 'job_2' } };
    const next = reduce(twice, { ...event, seq: 11, value: other } as AssistantStreamEvent);
    expect(next.notices).toHaveLength(2);
  });
});
