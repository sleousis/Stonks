import greek from '../../core/i18n/el.json';
import { BROKER_REASONS, brokerWhy } from './broker-why';

describe('brokerWhy (U-15)', () => {
  it('has Greek for every sentence the server writes itself', () => {
    for (const reason of BROKER_REASONS) {
      expect((greek as Record<string, string>)[reason], reason).toBeTruthy();
    }
  });

  it('stands in a sentence: no second full stop, nothing about sending', () => {
    expect(brokerWhy('The broker did not answer. Nothing was sent. Try again in a minute.')).toBe(
      'the broker did not answer',
    );
    expect(brokerWhy('Key expired.')).toBe('Key expired');
    expect(brokerWhy(null)).toBe('no broker linked');
  });
});
