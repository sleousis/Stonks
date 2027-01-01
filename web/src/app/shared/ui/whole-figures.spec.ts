import { TestBed } from '@angular/core/testing';

import { WholeFigures, textRuns } from './whole-figures';

describe('textRuns', () => {
  it('keeps each figure whole and lets the words wrap', () => {
    expect(textRuns('About $1,200.00 on 2026-12-31')).toEqual([
      { text: 'About ', whole: false },
      { text: '$1,200.00', whole: true },
      { text: ' on ', whole: false },
      { text: '2026-12-31', whole: true },
    ]);
  });

  it('keeps a price whole when its language puts a space that never breaks inside it', () => {
    // French groups with U+202F, German and Greek put U+00A0 before the sign.
    for (const price of ['1\u202f234,56\u00a0€', '1.200,00\u00a0€']) {
      expect(textRuns(`Total ${price} net`)).toEqual([
        { text: 'Total ', whole: false },
        { text: price, whole: true },
        { text: ' net', whole: false },
      ]);
    }
  });

  it('lets a long id wrap', () => {
    expect(textRuns('usr_88fa56223e0c77aa01')).toEqual([
      { text: 'usr_88fa56223e0c77aa01', whole: false },
    ]);
  });

  it('gives nothing for an empty text', () => expect(textRuns('')).toEqual([]));
});

describe('WholeFigures', () => {
  it('shows the text unchanged, spaces included', async () => {
    const fixture = TestBed.createComponent(WholeFigures);
    fixture.componentRef.setInput('text', 'Buy 12 at $4.50 each');
    await fixture.whenStable();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toBe('Buy 12 at $4.50 each');
    expect([...el.querySelectorAll('.whole')].map((s) => s.textContent)).toEqual(['12', '$4.50']);
  });
});
