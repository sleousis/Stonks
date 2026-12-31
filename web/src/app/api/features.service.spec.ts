import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { nextRequest, page } from '../../testing/http';
import { FeaturesService } from './features.service';
import { provideApi } from './provide-api';

describe('FeaturesService', () => {
  let api: FeaturesService;
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    api = TestBed.inject(FeaturesService);
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function answer(asked: Promise<boolean>, path: string, body: object): Promise<boolean> {
    (await nextRequest(controller, path)).flush(body);
    return asked;
  }

  it('says the assistant is on once a model is set up', async () => {
    const path = '/api/assistant/status';
    expect(await answer(api.assistant(), path, { configured: true })).toBe(true);
    expect(await answer(api.assistant(), path, { configured: false })).toBe(false);
  });

  it('says options are on once a chain is stored', async () => {
    const path = '/api/options/underlyings';
    expect(await answer(api.options(), path, page([{ underlying: 'SPY.US' }]))).toBe(true);
    expect(await answer(api.options(), path, page([]))).toBe(false);
  });

  it('says nothing trades during the day, real-time prices or not (AO-11)', async () => {
    const path = '/api/stream/status';
    const off = { engine_enabled: true, streaming_enabled: true, engine_books: 0, engines: [] };
    expect(await answer(api.intraday(), path, off)).toBe(false);
    expect(await answer(api.intraday(), path, { ...off, engine_books: 1 })).toBe(true);
    expect(await answer(api.intraday(), path, { ...off, engines: [{}] })).toBe(true);
  });

  it('says a new fit waits', async () => {
    const path = '/api/model-versions/candidates';
    expect(await answer(api.models(), path, page([{ strategy_id: 'x', version: 2 }]))).toBe(true);
    expect(await answer(api.models(), path, page([]))).toBe(false);
  });
});
