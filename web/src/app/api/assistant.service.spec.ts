import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { nextRequest } from '../../testing/http';
import { AssistantService, toCatalog } from './assistant.service';
import { provideApi } from './provide-api';

export const STATUS_JSON = {
  configured: true,
  model: 'qwen3.5:9b-q4_K_M',
  reachable: true,
  capabilities: { tools: true, vision: false, thinking: true },
  visionModelsInstalled: ['llava:7b'],
  envelope: {
    mode: 'frozen',
    frozenUntil: '2026-12-06T15:00:00Z',
    reason: 'Many changes in a short time',
    liveSuggestions: true,
    researchWrites: [{ tool: 'create_price_alert', label: 'Create a price alert' }],
  },
  halts: [{ scope: 'Main', reason: 'Kill switch', since: null }],
  limits: {
    maxFileBytes: 1,
    maxFiles: 5,
    maxImageSide: 4096,
    maxVideoSeconds: 60,
    maxFrames: 8,
  },
  remoteModel: { host: 'gpu.example', accepted: false },
  role: 'trader',
  isAdmin: false,
  maxSteps: 8,
};

describe('AssistantService', () => {
  let controller: HttpTestingController;
  let svc: AssistantService;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    controller = TestBed.inject(HttpTestingController);
    svc = TestBed.inject(AssistantService);
  });
  afterEach(() => controller.verify());

  it('keeps `enabled` for the feature flags (configured)', async () => {
    const done = svc.status();
    (await nextRequest(controller, '/api/assistant/status')).flush(STATUS_JSON);
    expect((await done).enabled).toBe(true);
  });

  it('CHAT-SAFE-6 and CHAT-FAIL-2: maps the status view for the page and reads it quietly', async () => {
    const done = svc.shellStatus();
    const req = await nextRequest(controller, '/api/assistant/status');
    expect(req.request.headers.has('X-Stonks-Silent')).toBe(false); // the interceptor strips it
    req.flush(STATUS_JSON);
    const s = await done;
    expect(s.envelope).toMatchObject({ mode: 'frozen', reason: 'Many changes in a short time' });
    expect(s.envelope.researchWrites).toEqual(['Create a price alert']);
    expect(s.limits.maxFileBytes).toBe(1);
    expect(s.remoteModel).toBe('gpu.example');
    expect(s.capabilities.vision).toBe(false);
    expect(s.visionModelsInstalled).toEqual(['llava:7b']);
    expect(s.halts[0].scope).toBe('Main');
  });

  it('CHAT-MEM-1: a context under the floor becomes a warning with its fix', async () => {
    const done = svc.shellStatus();
    (await nextRequest(controller, '/api/assistant/status')).flush({
      ...STATUS_JSON,
      warnings: [{ code: 'context_floor', adminFix: 'Set OLLAMA_CONTEXT_LENGTH=32768.' }],
    });
    expect((await done).contextFloor).toEqual({ fix: 'Set OLLAMA_CONTEXT_LENGTH=32768.' });
    const fine = svc.shellStatus();
    (await nextRequest(controller, '/api/assistant/status')).flush(STATUS_JSON);
    expect((await fine).contextFloor).toBeNull();
  });

  it('CHAT-PERF-6: warm posts without a body', async () => {
    const done = svc.warm();
    (await nextRequest(controller, '/api/assistant/warm', 'POST')).flush(null, {
      status: 202,
      statusText: 'Accepted',
    });
    await done;
  });

  it('CHAT-CONV-14: the tool catalog groups tools by category with their badges', () => {
    const cat = toCatalog({
      catalogVersion: 'v1',
      categories: [
        { name: 'market_data', about: 'Prices', enabled: true, tools: ['get_prices', 'gone'] },
      ],
      tools: [{ name: 'get_prices', label: 'Read prices', verb: 'Read', badge: 'reads' }],
      researchWrites: [],
    });
    expect(cat.categories[0]).toMatchObject({
      id: 'market_data',
      label: 'Market data',
      description: 'Prices',
    });
    expect(cat.categories[0].tools).toEqual([
      { name: 'get_prices', label: 'Read prices', badge: 'reads', researchWrite: false },
    ]);
  });
});
