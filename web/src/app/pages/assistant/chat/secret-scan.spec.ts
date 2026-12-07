import { ibanValid, secretKind } from './secret-scan';

describe('secretKind', () => {
  it.each([
    ['my key is sk-abcdefghijklmnopqrstuvwx', 'an API key'],
    ['AKIAABCDEFGHIJKLMNOP', 'an API key'],
    ['password: hunter22', 'a password'],
    ['otpauth://totp/Stonks?secret=JBSWY3DPEHPK3PXP', 'a TOTP seed'],
    ['send to DE89 3704 0044 0532 0130 00 please', 'an IBAN'],
  ])('CHAT-SAFE-19: warns on %s', (text, kind) => {
    expect(secretKind(text)).toBe(kind);
  });

  it.each(['buy 10 AAPL at 190', 'what is my P&L', 'order DE12 3456 7890 1234 5678 99'])(
    'CHAT-SAFE-19: plain text %s passes',
    (text) => {
      expect(secretKind(text)).toBeNull();
    },
  );

  it('CHAT-SAFE-19: IBANs use the mod-97 check', () => {
    expect(ibanValid('DE89370400440532013000')).toBe(true);
    expect(ibanValid('DE00370400440532013000')).toBe(false);
  });
});
