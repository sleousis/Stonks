import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { nextRequest, page, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { PortfoliosPage } from './portfolios.page';
import portfoliosRoutes from './portfolios.routes';

describe('PortfoliosPage', () => {
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  it('holds your portfolios in the Portfolio workspace (F3)', async () => {
    const fixture = TestBed.createComponent(PortfoliosPage);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/portfolios')).flush(
      page([book({ id: 'pf_1', name: 'Main', is_default: true })]),
    );
    (await nextRequest(controller, '/api/stream/engine-books')).flush({
      engine_enabled: false,
      items: [],
    });
    (await nextRequest(controller, '/api/portfolio/construction')).flush({
      portfolio_id: 'pf_1',
      recorded: false,
      knobs: [],
    });
    (await nextRequest(controller, '/api/audit/portfolios/pf_1')).flush(page([]));
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('h1')?.textContent).toContain('Portfolios');
    expect(el.querySelector('app-portfolios-panel')).not.toBeNull();
    expect(el.textContent).toContain('Main');
    // What changed on the picked portfolio (REQ-UX-AUDIT-1).
    expect(el.querySelector('app-change-history')?.textContent).toContain('Change history');
    // No engine book on any portfolio: the engine books card stays out of the way (ADV4).
    expect(el.textContent).not.toContain('Intraday engine books');
  });

  it('is one titled route', () => {
    expect(portfoliosRoutes.map((r) => [r.path, r.title])).toEqual([['', 'Portfolios']]);
  });
});
