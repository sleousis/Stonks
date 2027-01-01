import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { tick } from '../../../../testing/http';
import type { FactorCatalogView } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { FACTOR_CATALOG, PIOTROSKI } from './factor-test-fixtures';
import { FactorsPage } from './factors.page';
import { provideFakeDataCoverage } from '../../../../testing/fake-data-coverage';

describe('FactorsPage', () => {
  let fixture: ComponentFixture<FactorsPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let queries: Record<string, string>[];
  let catalog: FactorCatalogView;
  let status: number;

  beforeEach(async () => {
    queries = [];
    catalog = FACTOR_CATALOG;
    status = 200;
    TestBed.configureTestingModule({
      imports: [FactorsPage],
      providers: [
        provideFakeDataCoverage(),
        ...provideApi(),
        provideHttpClientTesting(),
        provideRouter([]),
      ],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(FactorsPage);
    el = fixture.nativeElement;
    fixture.detectChanges();
    await settle();
  });

  afterEach(() => controller.verify());

  function respond(req: TestRequest): void {
    const url = new URL(req.request.urlWithParams, 'http://localhost');
    if (url.pathname !== '/api/factors') throw new Error(`unexpected ${url.pathname}`);
    queries.push(Object.fromEntries(url.searchParams));
    if (status !== 200)
      return req.flush({ title: 'x', status, detail: 'Down.' }, { status, statusText: 'x' });
    req.flush(catalog);
  }

  async function settle(rounds = 6): Promise<void> {
    for (let i = 0; i < rounds; i++) {
      controller.match(() => true).forEach(respond);
      await tick(5);
      fixture.detectChanges();
    }
  }

  function rows(): string[] {
    return [...el.querySelectorAll('app-data-table tbody tr')].map((r) => r.textContent!);
  }

  it('lists every factor by its name, the id in its detail, with its family and direction (F59)', async () => {
    expect(queries[0]).toEqual({});
    const r = rows();
    expect(r.length).toBe(3);
    expect(r.join()).toContain('Lower'); // low_vol_60
    const link = el.querySelector<HTMLAnchorElement>('a[href="/lab/factors/mom_12_1"]');
    expect(link?.textContent).not.toContain('mom_12_1');
    const row = link!.closest('tr')!;
    expect(row.textContent).not.toContain('mom_12_1');
    row.querySelector<HTMLButtonElement>('button.row-toggle')!.click();
    fixture.detectChanges();
    expect(el.querySelector('tr.detail-row')?.textContent).toContain('mom_12_1');
    const headers = [...el.querySelectorAll('thead th')].map((th) => th.textContent?.trim());
    expect(headers.join('|')).not.toMatch(/\bSet\b/);
    expect(el.querySelector('.count')!.textContent).toContain('3');
    expect(el.querySelector('a[href="/lab/factors/formula"]')?.textContent).toContain(
      'Write a formula',
    );
  });

  it('keeps research sets such as alpha158 behind Show research sets', async () => {
    catalog = {
      ...FACTOR_CATALOG,
      factors: [
        ...FACTOR_CATALOG.factors,
        {
          ...FACTOR_CATALOG.factors[0],
          id: 'KMID',
          description: 'K-bar middle',
          set: 'alpha158',
          family: 'kbar',
        },
      ],
      sets: [...FACTOR_CATALOG.sets, { name: 'alpha158', count: 1 }],
      families: [...FACTOR_CATALOG.families, 'kbar'],
    };
    // Reload the catalog with a research set in it.
    fixture.componentRef.setInput('family', 'x');
    fixture.detectChanges();
    fixture.componentRef.setInput('family', undefined);
    await settle();
    expect(rows().join()).not.toContain('K-bar middle');
    expect(el.querySelector('#factor-set')!.textContent).not.toContain('alpha158');
    expect(el.querySelector('#factor-family')!.textContent).not.toContain('kbar');
    const toggle = [...el.querySelectorAll<HTMLLabelElement>('label.check')].find((l) =>
      l.textContent!.includes('Show research sets'),
    )!;
    toggle.querySelector('input')!.click();
    fixture.detectChanges();
    expect(rows().join()).toContain('K-bar middle');
    expect(el.querySelector('#factor-set')!.textContent).toContain('alpha158');
  });

  it('filters by typed text on the page', () => {
    const search = el.querySelector<HTMLInputElement>('#factor-search')!;
    search.value = 'piotroski';
    search.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(rows().length).toBe(1);
    expect(rows()[0]).toContain('Piotroski F-score');
    search.value = 'nothing like it';
    search.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(el.textContent).toContain('No factor matches');
  });

  it('asks the server for one set, family or kind', async () => {
    fixture.componentRef.setInput('set', 'fundamentals');
    fixture.componentRef.setInput('kind', 'fundamental');
    fixture.componentRef.setInput('family', 'quality');
    catalog = { ...FACTOR_CATALOG, factors: [PIOTROSKI] };
    fixture.detectChanges();
    await settle();
    expect(queries.at(-1)).toEqual({ set: 'fundamentals', family: 'quality', kind: 'fundamental' });
    expect(rows().length).toBe(1);
    const setSelect = el.querySelector<HTMLSelectElement>('#factor-set')!;
    expect(setSelect.value).toBe('fundamentals');
  });

  it('shows loading first, and what to do when nothing matches (REQ-UNIV-XC-11)', async () => {
    const fresh = TestBed.createComponent(FactorsPage);
    fresh.detectChanges();
    const page: HTMLElement = fresh.nativeElement;
    expect(page.querySelector('app-loading-state')!.textContent).toContain(
      'Loading the factor library',
    );
    await settle();
    fresh.detectChanges();
    const search = page.querySelector<HTMLInputElement>('#factor-search')!;
    search.value = 'no such factor';
    search.dispatchEvent(new Event('input'));
    fresh.detectChanges();
    const empty = page.querySelector('app-empty-state')!.textContent!;
    expect(empty).toContain('No factor matches');
    expect(empty).toContain('write a formula of your own');
  });

  it('shows an error with retry when the library fails to load', async () => {
    status = 500;
    fixture.componentRef.setInput('set', 'classic');
    fixture.detectChanges();
    await settle();
    expect(el.textContent).toContain('Could not load the factor library');
    status = 200;
    [...el.querySelectorAll<HTMLButtonElement>('button')]
      .find((b) => b.textContent!.includes('Try again'))!
      .click();
    await settle();
    expect(rows().length).toBe(3);
  });
});
