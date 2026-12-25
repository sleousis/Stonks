import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { nextRequest } from '../../testing/http';
import { AssistantConversationsService, PAGE_SIZE } from './assistant-conversations.service';
import { provideApi } from './provide-api';

const VIEW = {
  id: 'c1',
  title: 'Drawdown',
  createdAt: '2026-12-06T08:00:00Z',
  updatedAt: '2026-12-06T09:00:00Z',
  pinned: true,
  skill: { id: 'review', name: 'review', deleted: false },
  portfolio: { id: 'p1', name: 'Main', stamp: 'LIVE' },
  running: true,
  pendingOrders: 2,
};

describe('AssistantConversationsService', () => {
  let controller: HttpTestingController;
  let svc: AssistantConversationsService;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    controller = TestBed.inject(HttpTestingController);
    svc = TestBed.inject(AssistantConversationsService);
  });
  afterEach(() => controller.verify());

  it('CHAT-LIST-10: reads one page of 50 and says where the next starts', async () => {
    const page = svc.page(0);
    const req = await nextRequest(controller, '/api/assistant/conversations');
    expect(req.request.urlWithParams).toContain(`limit=${PAGE_SIZE}`);
    expect(req.request.headers.has('X-Stonks-Silent')).toBe(false);
    req.flush({ items: [VIEW], total: 120, limit: 50, offset: 0 });
    const got = await page;
    expect(got.nextCursor).toBe('1');
    expect(got.items[0]).toMatchObject({
      id: 'c1',
      pinned: true,
      skillName: 'review',
      portfolioLive: true,
      running: true,
      pendingOrders: 2,
    });
  });

  it('CHAT-SKILL-12: a deleted pinned skill reads as deleted, with no skill to use', async () => {
    const page = svc.page(0);
    const req = await nextRequest(controller, '/api/assistant/conversations');
    req.flush({
      items: [{ ...VIEW, skill: { id: 'review', name: 'review', deleted: true } }],
      total: 1,
      limit: 50,
      offset: 0,
    });
    const got = (await page).items[0];
    expect(got).toMatchObject({ skillId: null, skillName: null, skillDeleted: true });
  });

  it('CHAT-LIST-2: rename sends only the title', async () => {
    const done = svc.update('c1', { title: 'New name' });
    const req = await nextRequest(controller, '/api/assistant/conversations/c1', 'PATCH');
    expect(req.request.body).toEqual({ title: 'New name' });
    req.flush(VIEW);
    await done;
  });

  it('CHAT-LIST-5: removing a pinned skill clears it', async () => {
    const done = svc.update('c1', { skillId: null });
    const req = await nextRequest(controller, '/api/assistant/conversations/c1', 'PATCH');
    expect(req.request.body).toEqual({ clearSkill: true });
    req.flush(VIEW);
    await done;
  });

  it('CHAT-GENUI-22: delete can discard pending suggested orders too', async () => {
    const done = svc.delete('c1', true);
    const req = await nextRequest(controller, '/api/assistant/conversations/c1', 'DELETE');
    expect(req.request.urlWithParams).toContain('discard_orders=true');
    req.flush(null, { status: 204, statusText: 'No Content' });
    await done;
  });

  it('CHAT-LIST-3: restore brings a deleted chat back', async () => {
    const done = svc.restore('c1');
    (await nextRequest(controller, '/api/assistant/conversations/c1/restore', 'POST')).flush(VIEW);
    expect((await done).id).toBe('c1');
  });

  it('CHAT-LIST-6: search returns hits with the match range', async () => {
    const done = svc.search('sharpe');
    const req = await nextRequest(controller, '/api/assistant/search');
    req.flush({
      items: [
        {
          conversationId: 'c1',
          conversationTitle: 'T',
          messageId: 4,
          snippet: 'a sharpe b',
          matchStart: 2,
          matchEnd: 8,
        },
      ],
    });
    expect(await done).toEqual([
      {
        conversationId: 'c1',
        messageId: 4,
        title: 'T',
        snippet: 'a sharpe b',
        matchStart: 2,
        matchEnd: 8,
        query: 'sharpe',
      },
    ]);
  });

  it('CHAT-LIST-9: makes a share link and keeps the token from that answer only', async () => {
    const done = svc.share('c1', true);
    const req = await nextRequest(controller, '/api/assistant/conversations/c1/share', 'POST');
    expect(req.request.body).toEqual({ showToolData: true });
    req.flush({
      token: 'tok12345',
      path: '/assistant/shared/tok12345',
      createdAt: '2026-12-22T09:00:00Z',
      showToolData: true,
      messages: 3,
    });
    expect(await done).toEqual({
      path: '/assistant/shared/tok12345',
      createdAt: '2026-12-22T09:00:00Z',
      showToolData: true,
      messages: 3,
    });
  });

  it('CHAT-LIST-9: reads whether a chat is shared, and stops sharing', async () => {
    const state = svc.shareState('c1');
    (await nextRequest(controller, '/api/assistant/conversations/c1/share')).flush(null);
    expect(await state).toBeNull();
    const stop = svc.unshare('c1');
    (await nextRequest(controller, '/api/assistant/conversations/c1/share', 'DELETE')).flush(null);
    await stop;
  });

  it('CHAT-LIST-9: opens a shared chat by its token', async () => {
    const got = svc.shared('tok12345');
    const req = await nextRequest(controller, '/api/assistant/shared/tok12345');
    req.flush({
      title: 'Drawdown',
      sharedAt: '2026-12-22T09:00:00Z',
      showToolData: false,
      messages: [{ role: 'user', content: 'Why?', createdAt: '2026-12-22T08:00:00Z' }],
    });
    expect((await got).messages[0]).toMatchObject({ role: 'user', content: 'Why?' });
  });
});
