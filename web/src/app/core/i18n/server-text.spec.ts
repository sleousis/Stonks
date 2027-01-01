import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { activeLanguage } from './language';
import { serverText } from './server-text';
import { t } from './translate';

// REQ-QUAL-I18N-12
describe('serverText', () => {
  beforeEach(() => activeLanguage.set('el'));
  afterEach(() => activeLanguage.set('en'));

  it('keeps the figures and says the rest in Greek', () => {
    expect(serverText('More stocks rose than fell: 12 up, 3 down.')).toBe(
      'Περισσότερες μετοχές ανέβηκαν παρά έπεσαν: 12 πάνω, 3 κάτω.',
    );
    expect(serverText('1 stock at a one year high and 4 stocks at a one year low.')).toBe(
      // The words for a stock belong to the whole console, so they are read, not spelled here.
      `${t('1 stock')} σε υψηλό ενός έτους και ${t('{n} stocks', { n: 4 })} σε χαμηλό ενός έτους.`,
    );
    expect(serverText('Expects +2.1%, leans long.')).toBe('Περιμένει +2.1%, κλίνει προς άνοδο.');
  });

  it('says a sentence without figures by its own text', () => {
    expect(serverText('No signal today.')).toBe('Κανένα σήμα σήμερα.');
  });

  it('shows a sentence it does not know as the server wrote it', () => {
    expect(serverText('Something new happened.')).toBe('Something new happened.');
    activeLanguage.set('en');
    expect(serverText('More stocks rose than fell: 12 up, 3 down.')).toBe(
      'More stocks rose than fell: 12 up, 3 down.',
    );
  });
});
