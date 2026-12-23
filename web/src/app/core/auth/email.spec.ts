import { FormControl } from '@angular/forms';
import { anyEmail } from './email';

/** REQ-QUAL-I18N-8: the console takes every address the server takes. */
describe('anyEmail', () => {
  const check = (value: string) => anyEmail(new FormControl(value));

  it('takes plain and internationalised addresses', () => {
    for (const ok of [
      'ada@example.com',
      'first.last+tag@sub.example.co.uk',
      'zoë@example.com',
      'anna@bücher.de',
      'χρήστης@παράδειγμα.ελ',
      '用户@例子.中国',
      '  ada@example.com  ',
    ]) {
      expect(check(ok), ok).toBeNull();
    }
  });

  it('leaves an empty field to the required check', () => {
    expect(check('')).toBeNull();
  });

  it('refuses what cannot be one address', () => {
    for (const bad of [
      'ada',
      'ada@',
      '@example.com',
      'ada@example',
      'ada@@example.com',
      'ada smith@example.com',
      'ada@exa mple.com',
      'ada@example..com',
      '<ada@example.com>',
    ]) {
      expect(check(bad), bad).toEqual({ email: true });
    }
  });
});
