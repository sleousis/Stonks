import { fold, foldedMatch } from './fold';

describe('fold', () => {
  it('drops case, accents and the dialytika', () => {
    expect(fold('Μέρισμα')).toBe('μερισμα');
    expect(fold('Προϊόν')).toBe('προιον');
    expect(fold('Nestlé')).toBe('nestle');
  });

  it('reads a capital word that ends in sigma like the same word in small letters', () => {
    expect(fold('ΤΙΜΕΣ')).toBe(fold('τιμές'));
    expect(fold('τιμές')).toContain(fold('ΤΙΜΕΣ'.slice(0, 4)));
  });

  it('finds what was typed without accents, and anything for an empty search', () => {
    expect(foldedMatch('ημερολογιο', 'Ημερολόγιο')).toBe(true);
    expect(foldedMatch(' ΜΕΡΙΣΜΑ ', null, 'Το μέρισμα')).toBe(true);
    expect(foldedMatch('  ', 'x')).toBe(true);
    expect(foldedMatch('μετοχη', 'Μέρισμα', undefined)).toBe(false);
  });
});
