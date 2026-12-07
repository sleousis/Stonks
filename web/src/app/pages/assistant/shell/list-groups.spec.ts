import { chat } from './testing';
import { filterByTitle, groupChats } from './list-groups';

// 2026-12-06 12:00 in Berlin.
const NOW = Date.parse('2026-12-06T11:00:00Z');

describe('groupChats', () => {
  it('CHAT-LIST-12: groups under Today, Yesterday, Previous 7 days and Older in the person zone', () => {
    const groups = groupChats(
      [
        chat('a', '2026-12-06T08:00:00Z'),
        chat('b', '2026-12-05T23:30:00Z'), // 00:30 on the 6th in Berlin: Today
        chat('c', '2026-12-05T10:00:00Z'),
        chat('d', '2026-12-01T10:00:00Z'),
        chat('e', '2026-11-01T10:00:00Z'),
      ],
      NOW,
      'Europe/Berlin',
    );
    expect(groups.map((g) => [g.label, g.chats.map((c) => c.id)])).toEqual([
      ['Today', ['a', 'b']],
      ['Yesterday', ['c']],
      ['Previous 7 days', ['d']],
      ['Older', ['e']],
    ]);
  });

  it('CHAT-LIST-7: pinned chats come first in their own group and archived ones stay out', () => {
    const groups = groupChats(
      [
        chat('a', '2026-12-06T08:00:00Z'),
        chat('p', '2026-11-01T08:00:00Z', { pinned: true }),
        chat('x', '2026-12-06T09:00:00Z', { archived: true }),
      ],
      NOW,
      'Europe/Berlin',
    );
    expect(groups.map((g) => [g.label, g.chats.map((c) => c.id)])).toEqual([
      ['Pinned', ['p']],
      ['Today', ['a']],
    ]);
  });

  it('CHAT-LIST-12: groups 1,000 chats in well under 50 ms', () => {
    const many = Array.from({ length: 1000 }, (_, i) =>
      chat(String(i), new Date(NOW - i * 3_600_000).toISOString()),
    );
    const start = performance.now();
    const groups = groupChats(many, NOW, 'Europe/Berlin');
    expect(performance.now() - start).toBeLessThan(50);
    expect(groups.reduce((n, g) => n + g.chats.length, 0)).toBe(1000);
  });
});

describe('filterByTitle', () => {
  it('CHAT-LIST-1: filters by title, ignoring case and accents', () => {
    const list = [
      chat('a', '2026-12-06T08:00:00Z', { title: 'Résumé of AAPL' }),
      chat('b', '2026-12-06T08:00:00Z', { title: 'Drawdown' }),
    ];
    expect(filterByTitle(list, 'resume').map((c) => c.id)).toEqual(['a']);
    expect(filterByTitle(list, '  ').map((c) => c.id)).toEqual(['a', 'b']);
  });
});
