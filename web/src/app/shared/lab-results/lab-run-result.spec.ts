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
    expect(day?.textContent).toContain('Prices up to Dec 1, 2026.');
  });

  it('says nothing about a data job when there was none, and links the Lab history', () => {
    const el = render(null);
    expect(el.querySelector('.data-job')).toBeNull();
    expect(el.querySelector('a[href="/lab/ledger"]')?.textContent).toContain('Lab history');
  });
});
