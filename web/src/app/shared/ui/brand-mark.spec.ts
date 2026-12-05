import { TestBed } from '@angular/core/testing';

import { BROKEN_LINE, BrandLockup, BrandMark, RISING_LINE, TICKET_PATH } from './brand-mark';

describe('BrandMark', () => {
  function render(mode?: string) {
    const fixture = TestBed.createComponent(BrandMark);
    if (mode) fixture.componentRef.setInput('mode', mode);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('is decorative and still by default: the full Ticket, the line cut through it', () => {
    const el = render();
    expect(el.getAttribute('aria-hidden')).toBe('true');
    expect(el.getAttribute('data-mode')).toBe('still');
    const ticket = el.querySelector('path.ticket')!;
    expect(ticket.getAttribute('d')).toBe(TICKET_PATH);
    const mask = el.querySelector('mask')!;
    expect(ticket.getAttribute('mask')).toBe(`url(#${mask.id})`);
    expect(mask.querySelector('path')!.getAttribute('d')).toBe(RISING_LINE);
  });

  it('draws the rising line alone while loading, over a faint base', () => {
    const el = render('loading');
    expect(el.querySelector('path.ticket')).toBeNull();
    expect(el.querySelector('path.base')!.getAttribute('d')).toBe(RISING_LINE);
    expect(el.querySelector('path.line')!.getAttribute('d')).toBe(RISING_LINE);
  });

  it('shows the line alone, still, as the empty-state mark', () => {
    const el = render('line');
    expect(el.querySelector('path.ticket')).toBeNull();
    expect(el.querySelector('path.base')).toBeNull();
    expect(el.querySelector('path.line')!.getAttribute('d')).toBe(RISING_LINE);
  });

  it('drops the end of the line when broken', () => {
    const el = render('broken');
    expect(el.getAttribute('data-mode')).toBe('broken');
    expect(el.querySelector('path.line')!.getAttribute('d')).toBe(BROKEN_LINE);
  });

  it('gives every instance its own mask, so two marks on a page do not share one', () => {
    const a = render().querySelector('mask')!.id;
    const b = render().querySelector('mask')!.id;
    expect(a).not.toBe(b);
  });
});

describe('BrandLockup', () => {
  it('is decorative unless it is given a name', () => {
    const fixture = TestBed.createComponent(BrandLockup);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.getAttribute('aria-hidden')).toBe('true');
    expect(el.getAttribute('role')).toBeNull();

    fixture.componentRef.setInput('label', 'Stonks');
    fixture.detectChanges();
    expect(el.getAttribute('role')).toBe('img');
    expect(el.getAttribute('aria-label')).toBe('Stonks');
    expect(el.getAttribute('aria-hidden')).toBeNull();
  });

  it('draws the Ticket and the outlined wordmark with the notched t, sized 6 to 1', () => {
    const fixture = TestBed.createComponent(BrandLockup);
    fixture.componentRef.setInput('height', 22);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const svg = el.querySelector('svg')!;
    expect(svg.getAttribute('height')).toBe('22');
    expect(svg.getAttribute('width')).toBe('132');
    expect(el.querySelector('path.ticket')!.getAttribute('d')).toBe(TICKET_PATH);
    const word = el.querySelector('path.word')!;
    expect(word.getAttribute('d')!.length).toBeGreaterThan(1000);
    const wordMask = el.querySelector(`mask#${word.getAttribute('mask')!.slice(5, -1)}`)!;
    expect(wordMask.querySelectorAll('circle').length).toBe(2);
    // No text: the word never waits for a font.
    expect(el.querySelector('text')).toBeNull();
  });
});
