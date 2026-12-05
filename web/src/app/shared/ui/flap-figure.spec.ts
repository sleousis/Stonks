import { TestBed } from '@angular/core/testing';

import { FLAP_STAGGER_MS, FlapFigure, flapCells } from './flap-figure';

describe('flapCells', () => {
  it('keeps a currency code together as one unit', () => {
    const cells = flapCells([], 'US$12,480', '', 1);
    expect(cells.filter((c) => c.unit).map((c) => c.ch)).toEqual(['US$']);
    expect(cells.filter((c) => !c.sep)).toHaveLength(5);
  });

  it('gives every digit a cell and leaves separators and units without one', () => {
    const cells = flapCells([], '$1,250', '.42', 1);
    expect(cells.map((c) => c.ch).join('')).toBe('$1,250.42');
    expect(cells.filter((c) => c.sep).map((c) => c.ch)).toEqual(['$', ',', '.']);
    expect(cells.filter((c) => c.unit).map((c) => c.ch)).toEqual(['$']);
    expect(cells.filter((c) => c.minor).map((c) => c.ch)).toEqual(['.', '4', '2']);
  });

  it('prints in from blank cells, left to right, 25ms apart', () => {
    const cells = flapCells([], '12', '', 1).filter((c) => !c.sep);
    expect(cells.every((c) => c.flipping && c.prev === '')).toBe(true);
    expect(cells.map((c) => c.delay)).toEqual([0, FLAP_STAGGER_MS]);
  });

  it('flips only the changed characters, right aligned like a board', () => {
    const before = flapCells([], '$980', '.10', 1);
    const after = flapCells(before, '$1,020', '.10', 2);
    const flipped = after.filter((c) => c.flipping).map((c) => `${c.prev}>${c.ch}`);
    // '$980.10' -> '$1,020.10': the cents hold, the $ and the comma never flip.
    expect(flipped).toEqual(['>1', '9>0', '8>2']);
    expect(after.filter((c) => c.flipping).map((c) => c.delay)).toEqual([0, 25, 50]);
    expect(after.at(-1)!.flipping).toBe(false);
  });
});

describe('FlapFigure', () => {
  afterEach(() => vi.useRealTimers());

  function render(value: string, minor = '') {
    const fixture = TestBed.createComponent(FlapFigure);
    fixture.componentRef.setInput('value', value);
    fixture.componentRef.setInput('minor', minor);
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('reads as one label: the cells are hidden and draw their glyphs from attributes', () => {
    const { fixture, el } = render('$1,250', '.42');
    expect(el.textContent!.trim()).toBe('$1,250.42');
    expect(el.querySelector('.board')!.getAttribute('aria-hidden')).toBe('true');
    expect(el.querySelectorAll('.cell')).toHaveLength(6);
    expect(el.querySelectorAll('.sep')).toHaveLength(3);
    fixture.componentRef.setInput('label', 'Portfolio value $1,250.42');
    fixture.detectChanges();
    expect(el.textContent!.trim()).toBe('Portfolio value $1,250.42');
  });

  it('flips a changed character, then settles into one glyph per cell', () => {
    vi.useFakeTimers();
    const { fixture, el } = render('104');
    vi.runAllTimers();
    fixture.detectChanges();
    expect(el.querySelectorAll('.fold')).toHaveLength(0);
    fixture.componentRef.setInput('value', '105');
    fixture.detectChanges();
    const folds = el.querySelectorAll('.fold');
    expect(folds).toHaveLength(1);
    expect(folds[0].getAttribute('data-ch')).toBe('4');
    expect(el.querySelector('.land')!.getAttribute('data-ch')).toBe('5');
    vi.runAllTimers();
    fixture.detectChanges();
    expect(el.querySelectorAll('.fold')).toHaveLength(0);
    expect([...el.querySelectorAll('.cell .g')].map((g) => g.getAttribute('data-ch'))).toEqual([
      '1',
      '0',
      '5',
    ]);
  });

  it('shows the first figure at rest when print is off, and darkens on ink', () => {
    const fixture = TestBed.createComponent(FlapFigure);
    fixture.componentRef.setInput('value', '42');
    fixture.componentRef.setInput('print', false);
    fixture.componentRef.setInput('ink', true);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelectorAll('.fold')).toHaveLength(0);
    expect(el.classList).toContain('ink');
  });
});
