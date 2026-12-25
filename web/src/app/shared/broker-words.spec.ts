import { afterEach, beforeAll, describe, expect, it } from 'vitest';

import { activeLanguage } from '../core/i18n/language';
import { loadGreek } from '../core/i18n/translate';
import { brokerClause, brokerWords } from './broker-words';

const MONEY = 'The account does not have enough money for this order.';

describe('brokerWords (REQ-LEAD-BRK-9)', () => {
  const before = activeLanguage();
  beforeAll(() => loadGreek());
  afterEach(() => activeLanguage.set(before));

  it('keeps the plain sentence in English', () => {
    activeLanguage.set('en');
    expect(brokerWords(`  ${MONEY} `)).toBe(MONEY);
    expect(brokerClause(MONEY)).toBe('The account does not have enough money for this order');
  });

  it('says it in Greek', () => {
    activeLanguage.set('el');
    expect(brokerWords(MONEY)).toBe('Ο λογαριασμός δεν έχει αρκετά χρήματα για αυτή την εντολή.');
    expect(brokerWords('The reason given was: "no such "x" $& ticker".')).toBe(
      'Ο λόγος που δόθηκε ήταν: «no such "x" $& ticker».',
    );
  });

  it('turns the fixed codes of the ledger into sentences', () => {
    activeLanguage.set('en');
    expect(brokerWords('not found at the broker: the submission never arrived')).toBe(
      'The order never reached the broker, so nothing was traded.',
    );
    expect(brokerWords('cancelled by the kill switch')).toBe(
      'Cancelled because trading was stopped.',
    );
  });

  it('leaves other words and nothing as they are', () => {
    activeLanguage.set('el');
    expect(brokerWords('limit 10 is not marketable')).toBe('limit 10 is not marketable');
    expect(brokerWords(' ')).toBeNull();
    expect(brokerClause(null)).toBeNull();
  });
});
