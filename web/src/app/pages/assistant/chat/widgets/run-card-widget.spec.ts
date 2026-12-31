import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { JobsApiService } from '../../../../api/jobs-api.service';
import { LabService } from '../../../../api/lab.service';
import { JobsService } from '../../../../core/jobs/jobs.service';
import { widget } from '../testing';
import { RunCardWidget, finishedLines, progressLine } from './run-card-widget';

function mount(
  data: Record<string, unknown>,
  cancel = vi.fn(async () => ({})),
  labRunResult = vi.fn(async (): Promise<unknown> => {
    throw new Error('not asked');
  }),
) {
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      {
        provide: JobsService,
        useValue: {
          track: vi.fn(() => {
            throw new Error('no stream in tests');
          }),
        },
      },
      { provide: JobsApiService, useValue: { cancel } },
      { provide: LabService, useValue: { labRunResult } },
    ],
  });
  const f = TestBed.createComponent(RunCardWidget);
  f.componentRef.setInput('widget', widget({ kind: 'run_card', data }));
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement, cancel };
}

describe('RunCardWidget', () => {
  it('CHAT-GENUI-12: a running job shows trials done out of budget, best score and Cancel through its route', async () => {
    const { f, el, cancel } = mount({
      jobId: 'job_1',
      strategy: 'momentum',
      status: 'running',
      trialsDone: 12,
      trialsBudget: 50,
      bestObjective: 1.23,
      objectiveName: 'Sharpe',
      elapsedS: 65,
    });
    expect(el.textContent).toContain('12 of 50 trials');
    expect(el.textContent).toContain('Best Sharpe 1.23');
    expect(el.querySelector('[role="progressbar"]')?.getAttribute('aria-valuenow')).toBe('24');
    const b = Array.from(el.querySelectorAll('button')).find(
      (x) => x.textContent?.trim() === 'Cancel',
    )!;
    b.click();
    await Promise.resolve();
    expect(cancel).toHaveBeenCalledWith('job_1');
    f.detectChanges();
    expect(progressLine(null, 50)).toBe('Starting');
  });

  it('CHAT-GENUI-13: a finished card always shows the verdict, deflated Sharpe or PBO and the trial count', () => {
    const { el } = mount({
      runId: 'run_1',
      strategy: 'momentum',
      status: 'succeeded',
      verdict: 'failed',
      deflatedSharpe: 0.41,
      pbo: 0.62,
      trials: 50,
    });
    expect(el.textContent).toContain('Survival tests failed');
    expect(el.textContent).toContain('Deflated Sharpe 0.41');
    expect(el.textContent).toContain('PBO 0.62');
    expect(el.textContent).toContain('50 trials');
    expect(el.querySelector('a')?.getAttribute('href')).toBe('/lab/ledger/run_1');
    expect(finishedLines({ strategy: 's', status: 'succeeded' })[0]).toBe('Survival tests not run');
  });

  it('CHAT-GENUI-13: a run with no verdict on the card never claims that no tests ran', () => {
    const { el } = mount({ jobId: 'j', kind: 'lab_sweep', strategy: 's', status: 'succeeded' });
    expect(el.textContent).not.toContain('Survival tests');
    expect(finishedLines({ strategy: 's', kind: 'backtest', status: 'succeeded' })).toEqual([
      'Survival tests not run',
    ]);
  });

  it('CHAT-GENUI-13: a failed run gives no verdict', () => {
    const { el } = mount({ jobId: 'j', kind: 'backtest', strategy: 's', status: 'failed' });
    expect(el.textContent).toContain('Failed');
    expect(el.textContent).not.toContain('Survival tests');
  });

  it('CHAT-TOOL-20: a failed cancel says so and the card keeps working', async () => {
    const { f, el } = mount(
      { jobId: 'job_1', strategy: 'm', status: 'running' },
      vi.fn(async () => {
        throw new Error('x');
      }),
    );
    await (f.componentInstance as RunCardWidget).cancel();
    f.detectChanges();
    expect(el.textContent).toContain('Cannot cancel right now');
  });

  it('CHAT-GENUI-13: a lab run that finished after the card was made loads its verdict', async () => {
    const labRunResult = vi.fn(async () => ({
      verdict: 'pass',
      best_score: 1.1,
      run_id: 'run_7',
      n_trials_run: 40,
      survival_reports: [
        { test_id: 'deflated_sharpe', passed: true, metrics: { dsr: 0.97 }, notes: '' },
        { test_id: 'pbo', passed: true, metrics: { pbo: 0.12 }, notes: '' },
      ],
    }));
    const { f, el } = mount(
      { jobId: 'job_7', kind: 'lab_run', strategy: 'momentum', status: 'succeeded' },
      undefined,
      labRunResult,
    );
    await vi.waitFor(() => expect(labRunResult).toHaveBeenCalledWith('job_7'));
    await Promise.resolve();
    f.detectChanges();
    expect(el.textContent).toContain('Survival tests passed');
    expect(el.textContent).toContain('Deflated Sharpe 0.97');
    expect(el.textContent).toContain('PBO 0.12');
    expect(el.textContent).toContain('40 trials');
    expect(el.querySelector('a')?.getAttribute('href')).toBe('/lab/ledger/run_7');
    expect(labRunResult).toHaveBeenCalledTimes(1);
  });
});
