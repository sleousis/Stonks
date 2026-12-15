import {
  HttpTestingController,
  type TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { tick } from '../../../testing/http';
import type { ForecasterInfo } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { forecasterReads, forecasterState } from './forecasters';
import { ForecastersPage } from './forecasters.page';

const THETA: ForecasterInfo = {
  name: 'theta',
  description: 'The Theta method.',
  licence: null,
  cutoff: null,
  inputs: 'closes',
  pretrained: false,
  installed: true,
  install_hint: null,
  weights_cached: null,
};
const BOLT: ForecasterInfo = {
  name: 'chronos_bolt',
  description: 'Chronos-Bolt small.',
  licence: 'Apache-2.0',
  cutoff: '2024-11-25',
  inputs: 'closes',
  pretrained: true,
  installed: true,
  install_hint: null,
  weights_cached: false,
};
const KRONOS: ForecasterInfo = {
  name: 'kronos_small',
  description: 'Kronos-small.',
  licence: 'MIT',
  cutoff: '2025-06-30',
  inputs: 'ohlcv',
  pretrained: true,
  installed: false,
  install_hint: 'install the optional group',
  weights_cached: false,
};

describe('forecaster words', () => {
  it('says plainly whether a model can run here and what it reads', () => {
    expect(forecasterState(THETA)).toEqual({ key: 'ready', word: 'Ready', tone: 'positive' });
    expect(forecasterState(BOLT).key).toBe('no_weights');
    expect(forecasterState(BOLT).tone).toBe('warn');
    // not installed wins over missing weights: install first
    expect(forecasterState(KRONOS).key).toBe('not_installed');
    expect(forecasterReads('closes')).toBe('Closing prices');
    expect(forecasterReads('ohlcv')).toBe('Full candles and volume');
  });
});

describe('ForecastersPage', () => {
  let fixture: ComponentFixture<ForecastersPage>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let status: number;

  beforeEach(async () => {
    status = 200;
    TestBed.configureTestingModule({
      imports: [ForecastersPage],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(ForecastersPage);
    el = fixture.nativeElement;
  });

  afterEach(() => controller.verify());

  function respond(req: TestRequest): void {
    const url = new URL(req.request.urlWithParams, 'http://localhost');
    if (url.pathname !== '/api/lab/forecasters') throw new Error(`unexpected ${url.pathname}`);
    if (status !== 200)
      return req.flush({ title: 'x', status, detail: 'Down.' }, { status, statusText: 'x' });
    req.flush([THETA, BOLT, KRONOS]);
  }

  async function settle(rounds = 6): Promise<void> {
    for (let i = 0; i < rounds; i++) {
      controller.match(() => true).forEach(respond);
      await tick(5);
      fixture.detectChanges();
    }
  }

  it('lists every model with what it reads, its cutoff and whether it runs here', async () => {
    fixture.detectChanges();
    await settle();
    const rows = [...el.querySelectorAll('app-data-table tbody tr')].map((r) => r.textContent!);
    expect(rows.length).toBeGreaterThanOrEqual(3);
    const text = el.textContent!;
    expect(text).toContain('Forecasting models');
    expect(text).toContain('chronos_bolt');
    expect(text).toContain('Not downloaded');
    expect(text).toContain('Not installed');
    expect(text).toContain('Ready');
    expect(text).toContain('Full candles and volume');
    expect(text).toContain('2 models cannot run on this server yet');
  });

  it('shows a plain error with a retry when the list cannot load', async () => {
    status = 503;
    fixture.detectChanges();
    await settle();
    expect(el.querySelector('app-error-state')).not.toBeNull();
    expect(el.textContent).toContain('Could not load the forecasting models');
  });
});
