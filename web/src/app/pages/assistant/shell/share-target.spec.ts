import { mergeShared, SHARE_PARAMS, sharedText } from './share-target';

describe('share target', () => {
  it('CHAT-PHONE-12: shared title, text and link become one draft text', () => {
    expect(
      sharedText({
        [SHARE_PARAMS.title]: 'Apple results',
        [SHARE_PARAMS.text]: 'Revenue up 8%',
        [SHARE_PARAMS.url]: 'https://example.com/aapl',
      }),
    ).toBe('Apple results\nRevenue up 8%\nhttps://example.com/aapl');
  });

  it('CHAT-PHONE-12: no shared fields means no share', () => {
    expect(sharedText({})).toBeNull();
    expect(sharedText({ m: '4', [SHARE_PARAMS.text]: '   ' })).toBeNull();
  });

  it('CHAT-PHONE-12: a link that is also inside the text is not repeated', () => {
    expect(
      sharedText({
        [SHARE_PARAMS.text]: 'Look at https://example.com/x',
        [SHARE_PARAMS.url]: 'https://example.com/x',
      }),
    ).toBe('Look at https://example.com/x');
  });

  it('CHAT-PHONE-12: repeated params and very long text are bounded', () => {
    const long = 'a'.repeat(50_000);
    const out = sharedText({ [SHARE_PARAMS.text]: [long, 'second'] });
    expect(out!.length).toBeLessThanOrEqual(20_000);
  });

  it('CHAT-PHONE-12: a share is added under an unsent draft, never replacing it', () => {
    expect(mergeShared('', 'shared')).toBe('shared');
    expect(mergeShared('my question', 'shared')).toBe('my question\n\nshared');
  });
});
