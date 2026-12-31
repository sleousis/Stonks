import type { Routes } from '@angular/router';

import { adminGuard } from '../../core/auth/auth.guards';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: 'admin',
    title: msg('Assistant quality'),
    canActivate: [adminGuard],
    loadComponent: () => import('./admin/metrics.page').then((m) => m.AssistantMetricsPage),
  },
  {
    // A chat someone shared with a read-only link (CHAT-LIST-9).
    path: 'shared/:token',
    title: msg('Shared chat'),
    loadComponent: () => import('./shared/shared-chat.page').then((m) => m.SharedChatPage),
  },
  {
    // Questions the assistant asks for you on a schedule (CHAT-TASK).
    path: 'tasks',
    title: msg('Assistant tasks'),
    loadComponent: () => import('./tasks/tasks.page').then((m) => m.AssistantTasksPage),
  },
  {
    // One page for the list and every chat, so moving between chats keeps
    // the list, the sheets and the composer (CHAT-PHONE-15). The child paths
    // only carry the chat id; ?m=<message id> opens at that message.
    path: '',
    title: msg('Assistant'),
    // Stays open offline: chats read from memory, sends wait (CHAT-CONV-24, CHAT-PHONE-17).
    data: { worksOffline: true },
    loadComponent: () => import('./assistant.page').then((m) => m.AssistantPage),
    children: [
      { path: '', children: [] },
      { path: ':id', children: [] },
    ],
  },
] satisfies Routes;
