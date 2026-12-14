import { DOCUMENT } from '@angular/common';
import { TestBed } from '@angular/core/testing';
import { Title } from '@angular/platform-browser';

import { moneyHidden } from '../format/format';
import { maskAmounts, privateText } from './amounts';
import { PrivateTitle } from './private-title';

describe('maskAmounts', () => {
  it.each([
    ['Bought 10 AAPL for $1,901.00', 'Bought 10 AAPL for $•••••'],
    ['P&L -€250.10 today', 'P&L €••••• today'],
    ['Worth 1.234,56 € now', 'Worth ••••• € now'],
    ['Cash 1,234.56 USD', 'Cash ••••• USD'],
    ['Paid EUR 12 and US$3.4M', 'Paid EUR ••••• and US$•••••'],
  ])('masks %s', (text, masked) => {
    expect(maskAmounts(text)).toBe(masked);
  });

  it.each(['Up 1.23% since 2026-01-05', '10 shares of AAPL.US', 'Run 1234 is done', 'S&P 500'])(
    'leaves %s alone',
    (text) => {
      expect(maskAmounts(text)).toBe(text);
    },
  );
});

describe('PrivateTitle', () => {
  afterEach(() => moneyHidden.set(false));

  it('masks an amount in the tab title while amounts are hidden', () => {
    TestBed.configureTestingModule({ providers: [{ provide: Title, useExisting: PrivateTitle }] });
    const doc = TestBed.inject(DOCUMENT);
    const title = TestBed.inject(Title);
    title.setTitle('Main, $12,400 – Stonks');
    expect(doc.title).toBe('Main, $12,400 – Stonks');
    moneyHidden.set(true);
    TestBed.tick();
    expect(doc.title).toBe('Main, $••••• – Stonks');
    title.setTitle('Cash 5 USD – Stonks');
    expect(doc.title).toBe('Cash ••••• USD – Stonks');
    moneyHidden.set(false);
    TestBed.tick();
    expect(doc.title).toBe('Cash 5 USD – Stonks');
  });

  it('privateText follows the switch', () => {
    expect(privateText('$5')).toBe('$5');
    moneyHidden.set(true);
    expect(privateText('$5')).toBe('$•••••');
  });
});
