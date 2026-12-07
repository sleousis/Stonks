import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { nextRequest } from '../../testing/http';
import { AssistantPrefsService } from './assistant-prefs.service';
import { provideApi } from './provide-api';

describe('AssistantPrefsService', () => {
  let controller: HttpTestingController;
  let svc: AssistantPrefsService;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    controller = TestBed.inject(HttpTestingController);
    svc = TestBed.inject(AssistantPrefsService);
  });
  afterEach(() => controller.verify());

  it('CHAT-STATE-3 and CHAT-KEY-3: reads defaults (notify off, single keys on)', async () => {
    const done = svc.get();
    (await nextRequest(controller, '/api/assistant/prefs')).flush({});
    expect(await done).toMatchObject({
      firstVisitDone: false,
      singleKeyShortcuts: true,
      notifyOnReady: false,
    });
  });

  it('CHAT-MEM-11: saving instructions sends the version it started from', async () => {
    const done = svc.update({ customInstructions: 'Use EUR.' }, 2);
    const req = await nextRequest(controller, '/api/assistant/prefs', 'PUT');
    expect(req.request.body).toEqual({ instructions: 'Use EUR.', baseInstructionsVersion: 2 });
    req.flush({ instructions: 'Use EUR.', instructionsVersion: 3 });
    expect((await done).customInstructionsVersion).toBe(3);
  });
});
