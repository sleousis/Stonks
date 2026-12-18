import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { nextRequest } from '../../testing/http';
import { AssistantSkillsService, SkillConflict } from './assistant-skills.service';
import { provideApi } from './provide-api';

const SKILL = {
  id: 's1',
  source: 'user',
  name: 'review',
  description: 'd',
  body: 'b',
  allowedTools: null,
  version: 3,
  readOnly: false,
};

describe('AssistantSkillsService', () => {
  let controller: HttpTestingController;
  let svc: AssistantSkillsService;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    controller = TestBed.inject(HttpTestingController);
    svc = TestBed.inject(AssistantSkillsService);
  });
  afterEach(() => controller.verify());

  it('CHAT-SKILL-1: creates a skill with its tool list', async () => {
    const done = svc.create({
      name: 'review',
      description: 'd',
      body: 'b',
      tools: ['get_positions'],
    });
    const req = await nextRequest(controller, '/api/assistant/skills', 'POST');
    expect(req.request.body).toEqual({
      name: 'review',
      description: 'd',
      body: 'b',
      allowedTools: ['get_positions'],
    });
    req.flush(SKILL);
    expect((await done).version).toBe(3);
  });

  it('CHAT-SKILL-13: a stale save becomes a SkillConflict with the newer version', async () => {
    const done = svc.update('s1', { name: 'review', description: 'd', body: 'b', tools: null }, 2);
    const req = await nextRequest(controller, '/api/assistant/skills/s1', 'PUT');
    expect(req.request.body.baseVersion).toBe(2);
    req.flush(
      {
        type: 'about:blank',
        status: 409,
        title: 'Assistant',
        detail: 'changed',
        code: 'skill_conflict',
        current: { ...SKILL, version: 4 },
      },
      { status: 409, statusText: 'Conflict' },
    );
    const err = await done.catch((e) => e);
    expect(err).toBeInstanceOf(SkillConflict);
    expect((err as SkillConflict).current.version).toBe(4);
  });

  it("CHAT-SKILL-8: the list carries each skill's argument hint", async () => {
    const done = svc.list();
    (await nextRequest(controller, '/api/assistant/skills')).flush([
      { ...SKILL, source: 'builtin', readOnly: true, argumentHint: '<metric>' },
    ]);
    expect((await done)[0].argumentHint).toBe('<metric>');
  });

  it('CHAT-SKILL-14: a dry run sends the unsaved tool list and the chat', async () => {
    const done = svc.dryRun(['get_portfolio'], 'cnv_1');
    const req = await nextRequest(controller, '/api/assistant/skills/dry-run', 'POST');
    expect(req.request.body).toEqual({ allowedTools: ['get_portfolio'], conversationId: 'cnv_1' });
    req.flush({
      offered: [{ tool: 'get_portfolio', label: 'Read your portfolio' }],
      notOffered: [{ tool: 'x', label: 'x', reason: 'unknown' }],
      anyTool: false,
      researchOnly: true,
    });
    const got = await done;
    expect(got.offered[0].tool).toBe('get_portfolio');
    expect(got.notOffered[0]).toEqual({ tool: 'x', label: 'x', reason: 'unknown', category: null });
    expect(got.researchOnly).toBe(true);
  });

  it('CHAT-SKILL-3: built-in skills read as built-in', async () => {
    const done = svc.list();
    (await nextRequest(controller, '/api/assistant/skills')).flush([
      { ...SKILL, source: 'builtin', readOnly: true },
    ]);
    expect((await done)[0].builtin).toBe(true);
  });
});
