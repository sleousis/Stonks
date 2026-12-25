import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { nextRequest, tick } from '../../../../testing/http';
import type { FactorSourcesView } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { FactorSources, itemName } from './factor-sources';

const VIEW: FactorSourcesView = {
  factor_id: 'piotroski_f',
  ticker: 'BBB.US',
  as_of: '2026-09-25',
  statements: ['income_statement'],
  sources: [
    {
      statement: 'income_statement',
      period_end: '2025-12-31',
      frequency: 'A',
      line_item: 'revenue',
      source: 'sec',
      accession_number: '0000000001-26-000001',
      filing_date: '2026-02-20',
      grade: 'as_filed',
    },
    {
      statement: 'income_statement',
      period_end: '2025-12-31',
      frequency: 'A',
      line_item: 'net_income',
      source: 'vendor',
      accession_number: null,
      filing_date: '2026-02-20',
      grade: 'loaded_later',
    },
  ],
};

describe('FactorSources', () => {
  let fixture: ComponentFixture<FactorSources>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [FactorSources],
      providers: [...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(FactorSources);
    fixture.componentRef.setInput('factor', 'piotroski_f');
    fixture.componentRef.setInput('asOf', '2026-09-25');
    fixture.componentRef.setInput('tickers', ['AAA.US', 'BBB.US']);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => controller.verify());

  async function pick(name: string): Promise<void> {
    const select = el.querySelector<HTMLSelectElement>('#fs-ticker')!;
    select.value = name;
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
  }

  it('starts on the best name and asks for its sources', async () => {
    const select = el.querySelector<HTMLSelectElement>('#fs-ticker')!;
    expect(select.value).toBe('AAA.US');
    await pick('BBB.US');
    const req = await nextRequest(controller, '/api/factors/sources', 'POST');
    expect(req.request.body).toEqual({
      factor: 'piotroski_f',
      ticker: 'BBB.US',
      as_of: '2026-09-25',
    });
    req.flush(VIEW);
    await tick();
    fixture.detectChanges();
    const text = el.textContent ?? '';
    expect(text).toContain('SEC filing');
    expect(text).toContain('0000000001-26-000001');
    expect(text).toContain('Data vendor');
    expect(text).toContain('Read from the filing');
    expect(text).toContain('Loaded later');
  });

  it('says when a name has no statement figures', async () => {
    await pick('AAA.US');
    (await nextRequest(controller, '/api/factors/sources', 'POST')).flush({
      ...VIEW,
      ticker: 'AAA.US',
      sources: [],
    });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('[role="status"]')?.textContent).toContain(
      'No statement figures for AAA.US on 2026-09-25.',
    );
  });

  it('shows the error and offers a retry', async () => {
    await pick('AAA.US');
    (await nextRequest(controller, '/api/factors/sources', 'POST')).flush(
      { status: 422, detail: 'not a library factor or a valid formula' },
      { status: 422, statusText: 'Unprocessable Content' },
    );
    await tick();
    fixture.detectChanges();
    expect(el.textContent).toContain('Could not load the sources');
  });

  it('writes a line item in everyday words', () => {
    expect(itemName('net_income')).toBe('net income');
  });
});
