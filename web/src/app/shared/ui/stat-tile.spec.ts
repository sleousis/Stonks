import { TestBed } from '@angular/core/testing';

import { StatTile } from './stat-tile';

describe('StatTile', () => {
  function render(value: string) {
    const fixture = TestBed.createComponent(StatTile);
    fixture.componentRef.setInput('label', 'Leading');
    fixture.componentRef.setInput('value', value);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('lets a 34-character name wrap instead of scrolling sideways (UX-27)', () => {
    const el = render('stocks_on_the_move_long_3fa9c21b_x');
    expect(el.classList).toContain('text');
    expect(el.querySelector('.value')!.textContent).toContain('stocks_on_the_move');
  });

  it('holds the room of its detail line while loading, unseen (REQ-UX-PAGE-8)', () => {
    const fixture = TestBed.createComponent(StatTile);
    fixture.componentRef.setInput('label', 'Beta');
    fixture.componentRef.setInput('loading', true);
    fixture.componentRef.setInput('sample', 'Against SPY.US, 100% of holdings covered');
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const sample = el.querySelector('.sample')!;
    expect(sample.textContent).toBe('Against SPY.US, 100% of holdings covered');
    expect(sample.closest('[aria-hidden="true"]')).not.toBeNull();
    fixture.componentRef.setInput('loading', false);
    fixture.componentRef.setInput('value', '1.02');
    fixture.detectChanges();
    expect(el.querySelector('.sample')).toBeNull();
  });

  it('keeps a figure on one line', () => {
    expect(render('+5.24%').classList).not.toContain('text');
    expect(render('$12,400').classList).not.toContain('text');
  });

  it('keeps a money figure with a currency code in the display face', () => {
    expect(render('US$10,000.00').classList).not.toContain('text');
    expect(render('-US$1,204.50').classList).not.toContain('text');
    expect(render('CHF 3,400').classList).not.toContain('text');
    expect(render('€2,100').classList).not.toContain('text');
  });

  it('drops its box when bare, for a divided strip inside a panel', () => {
    const fixture = TestBed.createComponent(StatTile);
    fixture.componentRef.setInput('label', 'Cash');
    fixture.componentRef.setInput('value', '$1,200');
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.classList).not.toContain('bare');
    fixture.componentRef.setInput('bare', true);
    fixture.detectChanges();
    expect(el.classList).toContain('bare');
  });

  it('marks a phrase as text so it is set quietly in the body face', () => {
    expect(render('Too early to tell').classList).toContain('text');
  });

  it('sets a time ago or a count in words in the text face, not the mono', () => {
    expect(render('1h ago').classList).toContain('text');
    expect(render('5 of 5').classList).toContain('text');
    expect(render('12,400').classList).not.toContain('text');
  });
});
