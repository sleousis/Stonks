import { COPY } from './copy';
import { noticeText } from './notice-line';
import { COPY as SHELL_COPY } from '../shell/copy';

describe('noticeText', () => {
  it('CHAT-MEM-7 and CHAT-MEM-8: dropped or cut context says older messages are not sent', () => {
    expect(noticeText({ kind: 'context_dropped', data: {} })).toBe(COPY['C-MEM-2-plain']);
    expect(noticeText({ kind: 'context_truncated', data: {} })).toBe(COPY['C-MEM-2-plain']);
    expect(noticeText({ kind: 'summarized', data: {} })).toBe(COPY['C-MEM-2']);
  });

  it('CHAT-MEM-12: a saved memory says so in the chat', () => {
    expect(noticeText({ kind: 'memory_saved', data: { id: 'mem_1' } })).toBe(SHELL_COPY['C-MEM-5']);
  });
});
