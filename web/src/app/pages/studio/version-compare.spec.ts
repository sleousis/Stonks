import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { VersionComparison } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { VersionCompare } from './version-compare';

const RESULT = {
  job_id: 'job_1',
  start: '2024-01-01',
  end: '2025-01-01',
  n_names: 20,
  made: 0.1,
  worst_drop: -0.05,
  sharpe: 1.234,
  n_trades: 40,
  n_checks: 2,
};
const SIDE = {
  number: 1,
  name: 'Dip',
  updated_at: '2026-12-01T09:00:00Z',
  tested: true,
  on_trial: false,
  after_lockbox: false,
  result: RESULT,
};

const TWO: VersionComparison = {
  before: SIDE,
  after: {
    ...SIDE,
    number: 4,
    after_lockbox: true,
    result: { ...RESULT, made: 0.3, sharpe: null, n_checks: 7 },
  },
  changes: [
    { kind: 'added', text: { en: 'Added “RSI”.', el: '' }, block: 'rsi' },
    { kind: 'removed', text: { en: 'Removed “Price”.', el: '' }, block: 'close' },
  ],
  caveat: { en: 'The two tests read different days.', el: '' },
};

describe('VersionCompare (REQ-FLOW-VER-3)', () => {
  let fixture: ComponentFixture<VersionCompare>;
  let el: HTMLElement;

  async function create(body: VersionComparison): Promise<void> {
    TestBed.configureTestingModule({
      imports: [VersionCompare],
      providers: [...provideApi(), provideHttpClientTesting()],
    });
    const controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(VersionCompare);
    fixture.componentRef.setInput('draftId', 'draft_abc123');
    fixture.componentRef.setInput('first', 1);
    fixture.componentRef.setInput('second', 4);
    fixture.detectChanges();
    el = fixture.nativeElement;
    const read = await nextRequest(controller, '/api/studio/drafts/draft_abc123/compare');
    expect(read.request.urlWithParams).toContain('first=1&second=4');
    read.flush(body);
    await tick(2);
    fixture.detectChanges();
  }
  const row = (label: string) =>
    [...el.querySelectorAll('tbody tr')]
      .find((r) => r.querySelector('th')!.textContent!.trim() === label)!
      .querySelectorAll('td');

  it('says what changed, then both results with their checks', async () => {
    await create(TWO);
    expect([...el.querySelectorAll('.changes li')].map((li) => li.textContent!.trim())).toEqual([
      'Added “RSI”.',
      'Removed “Price”.',
    ]);
    expect([...row('Checks by then')].map((c) => c.textContent!.trim())).toEqual(['2', '7']);
    expect([...row('Sharpe ratio')].map((c) => c.textContent!.trim())).toEqual([
      '1.23',
      'Too few trades',
    ]);
    expect(el.textContent).toContain('The two tests read different days.');
    expect(el.querySelectorAll('thead th')[1].textContent).toContain('Made after you looked');
  });

  it('shows no figures table when neither version was tested', async () => {
    await create({
      ...TWO,
      before: { ...SIDE, result: null },
      after: { ...SIDE, number: 4, result: null },
      changes: [],
    });
    expect(el.querySelector('table')).toBeNull();
    expect(el.textContent).toContain('Both versions have the same rules.');
  });
});
