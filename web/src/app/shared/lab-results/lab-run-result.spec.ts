import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { LAB_RUN_VIEW } from '../../../testing/lab-fixtures';
import { LabRunResultView } from './lab-run-result';

describe('LabRunResultView', () => {
  function render(ensureJobId: string | null, fetched: boolean | null = true): HTMLElement {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(LabRunResultView);
    fixture.componentRef.setInput('result', { ...LAB_RUN_VIEW, ensure_job_id: ensureJobId });
    fixture.componentRef.setInput('fetched', fetched);
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  it('says when missing data was fetched first (the data job wrote rows)', () => {
    expect(render('job_e').querySelector('.data-job')?.textContent).toContain(
      'Missing prices were fetched first',
    );
  });

  it('names the last day of prices it read (REQ-DATA-LOSS-3)', () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(LabRunResultView);
    fixture.componentRef.setInput('result', { ...LAB_RUN_VIEW, data_as_of: '2026-12-01' });
    fixture.detectChanges();
    const day = (fixture.nativeElement as HTMLElement).querySelector('.data-day');
    expect(day?.textContent).toContain('Prices up to 2026-12-01.');
  });

  it('says nothing about a data job when there was none, and links the Lab history', () => {
    const el = render(null);
    expect(el.querySelector('.data-job')).toBeNull();
    expect(el.querySelector('a[href="/lab/ledger"]')?.textContent).toContain('Lab history');
  });
});

describe('LabRunResultView best settings', () => {
  it('lists no rule spec as a setting: rules are the strategy, not a tuned value', () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(LabRunResultView);
    fixture.componentRef.setInput('result', {
      ...LAB_RUN_VIEW,
      best_params: { spec: { name: 'x', entry: { type: 'all', conditions: [] } } },
    });
    fixture.detectChanges();
    const section = (fixture.nativeElement as HTMLElement).querySelector(
      '[aria-labelledby="best-params-title"]',
    );
    expect(section?.querySelector('dl')).toBeNull();
    expect(section?.textContent).not.toContain('"entry"');
    expect(section?.textContent).toContain('It has no settings to tune.');
  });
});

describe('LabRunResultView haircut Sharpe (REQ-LAB-SURV-15)', () => {
  function render(extra: Partial<typeof LAB_RUN_VIEW>): HTMLElement {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(LabRunResultView);
    fixture.componentRef.setInput('result', { ...LAB_RUN_VIEW, ...extra });
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  it('shows the haircut Sharpe next to the raw one, with the tries it allows for', () => {
    const el = render({ validation_sharpe: 1.42, haircut_sharpe: 0.61, n_trials_class: 120 });
    expect(el.querySelector('.sharpe-raw')?.textContent).toContain('1.42');
    const cut = el.querySelector('.sharpe-haircut')?.textContent ?? '';
    expect(cut).toContain('Sharpe after the luck cut');
    expect(cut).toContain('0.61');
    expect(cut).toContain('Allows for all 120 settings tried');
  });

  it('shows neither without a Sharpe on unseen days', () => {
    const el = render({ validation_sharpe: null, haircut_sharpe: null });
    expect(el.querySelector('.sharpe-raw')).toBeNull();
    expect(el.querySelector('.sharpe-haircut')).toBeNull();
  });
});
