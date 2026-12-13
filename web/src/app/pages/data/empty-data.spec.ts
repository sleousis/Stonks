import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type Type } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { MeView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ADMIN, TRADER, VIEWER } from '../../../testing/auth-fixtures';
import { provideFakeChart } from '../../../testing/fake-chart';
import { nextRequest, page, tick } from '../../../testing/http';
import { CoveragePanel } from './coverage-panel';
import { InstrumentSearch } from './instrument-search';
import { PricePanel } from './price-panel';

/** A fresh install with nothing stored (REQ-DATA-SURF-11). */
describe('the data panels on a fresh install', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        provideFakeChart(),
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  async function render(
    me: MeView,
    component: Type<unknown>,
    inputs: Record<string, unknown> = {},
  ): Promise<string> {
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(http, '/api/auth/me')).flush(me);
    await loading;
    const fixture = TestBed.createComponent(component);
    for (const [k, v] of Object.entries(inputs)) fixture.componentRef.setInput(k, v);
    for (let i = 0; i < 8; i++) {
      fixture.detectChanges();
      await tick(1);
      for (const r of http.match(() => true)) r.flush(page([]));
    }
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('table, app-error-state')).toBeNull();
    return fixture.nativeElement.textContent as string;
  }

  const PANELS: [string, Type<unknown>, Record<string, unknown>, string][] = [
    ['coverage', CoveragePanel, {}, 'No price data yet'],
    ['instruments', InstrumentSearch, {}, 'No instruments yet'],
    ['prices', PricePanel, { empty: true }, 'No price data yet'],
  ];

  for (const [name, component, inputs, title] of PANELS) {
    for (const me of [TRADER, VIEWER]) {
      it(`${name}: a ${me.role} is told to ask an admin`, async () => {
        const text = await render(me, component, inputs);
        expect(text).toContain(title);
        expect(text).toContain('Ask an admin to load prices.');
        expect(text).not.toContain('Update data');
      });
    }
    it(`${name}: an admin is told to add a key and load prices`, async () => {
      const text = await render(ADMIN, component, inputs);
      expect(text).toContain(title);
      expect(text).toContain('Add a data key on the server, then load prices with Update data');
    });
  }
});
