import type { HaltView } from '../../api/models';
import { haltCancelText, notCancelledText } from './halt-cancels';

const halt = (statuses: string[], elsewhere?: number) =>
  ({
    cancels: statuses.map((status) => ({ status })),
    cancels_failed_elsewhere: elsewhere,
  }) as unknown as HaltView;

describe('what came of the cancels (REQ-PORT-HALT-9)', () => {
  it.each<[string, HaltView, string]>([
    ['nothing to cancel', halt([]), ''],
    ['an answer from before the field', {} as HaltView, ''],
    ['one of yours', halt(['failed']), '1 order at your broker is NOT cancelled.'],
    [
      "yours, then other people's, then the rest",
      halt(['confirmed', 'failed', 'failed'], 3),
      "2 orders at your broker are NOT cancelled. 3 orders in other people's portfolios are NOT cancelled. 1 order at your broker is cancelled.",
    ],
    ['only one elsewhere', halt([], 1), "1 order in another person's portfolio is NOT cancelled."],
  ])('counts them, failures first: %s', (_name, h, text) => {
    expect(haltCancelText(h)).toBe(text);
  });

  it('names only the failures when that is all that matters', () => {
    expect(notCancelledText(halt(['confirmed', 'sent'], 0))).toBe('');
    expect(notCancelledText(halt(['confirmed', 'failed'], 1))).toBe(
      "1 order at your broker is NOT cancelled. 1 order in another person's portfolio is NOT cancelled.",
    );
  });
});
