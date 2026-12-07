import { focusAfterSend, focusAfterStop, focusOnOpen, focusOnSuggestedOrder } from './focus';

describe('focus rules', () => {
  it('CHAT-A11Y-4: focus stays in the composer after send and on open, and moves to Retry after a stop from elsewhere', () => {
    expect(focusAfterSend()).toBe('composer');
    expect(focusOnOpen()).toBe('composer');
    expect(focusAfterStop('elsewhere')).toBe('retry');
    expect(focusAfterStop('composer')).toBe('composer');
  });

  it('CHAT-A11Y-6: a suggested order takes focus only when the composer is empty and nothing was typed', () => {
    expect(focusOnSuggestedOrder(true, false)).toBe('order_card');
    expect(focusOnSuggestedOrder(false, false)).toBe('stay');
    expect(focusOnSuggestedOrder(true, true)).toBe('stay');
  });
});
