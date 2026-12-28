import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { OptionPayoffView } from '../../api/models';
import { DATED_PAYOFF, PAYOFF } from './options-test-fixtures';
import { PayoffDiagram } from './payoff-diagram';

describe('PayoffDiagram', () => {
  let fixture: ComponentFixture<PayoffDiagram>;
  let el: HTMLElement;

  function render(view: OptionPayoffView): void {
    TestBed.configureTestingModule({ imports: [PayoffDiagram] });
    fixture = TestBed.createComponent(PayoffDiagram);
    fixture.componentRef.setInput('payoff', view);
    el = fixture.nativeElement;
    fixture.detectChanges();
  }

  it('shows the figures, the drawing and the legs', () => {
    render(PAYOFF);
    const figures = el.querySelector('.figures')!.textContent!;
    expect(figures).toContain('Debit $200.00');
    expect(figures).toContain('$800.00');
    expect(figures).toContain('102');
    const svg = el.querySelector('figure.chart svg')!;
    expect(svg.getAttribute('role')).toBe('img');
    expect(svg.getAttribute('aria-label')).toBe(
      'Bull call spread on AAPL.US: Debit $200.00, max loss $200.00, max gain $800.00, breakeven $102.00.',
    );
    expect(el.querySelector('path.line')!.getAttribute('d')).toMatch(/^M/);
    expect(el.querySelector('line.spot')).not.toBeNull();
    const legs = [...el.querySelectorAll('.legs li')].map((li) => li.textContent!.trim());
    expect(legs[0]).toContain('Buy 1 call $100.00');
    expect(legs[1]).toContain('Sell 1 call $110.00');
    expect(legs[1]).toContain('$1.00');
  });

  it('says unlimited and none where a bound or breakeven is missing', () => {
    render({ ...PAYOFF, max_gain: null, breakevens: [], cost: -120 });
    const figures = el.querySelector('.figures')!.textContent!;
    expect(figures).toContain('Credit $120.00');
    expect(figures).toContain('Unlimited');
    expect(figures).toContain('None');
  });

  it('draws the value today and on the chosen date, named in a legend', () => {
    render(DATED_PAYOFF);
    expect(el.querySelector('path.line-today')!.getAttribute('d')).toMatch(/^M/);
    expect(el.querySelector('path.line-dated')!.getAttribute('d')).toMatch(/^M/);
    const legend = [...el.querySelectorAll('.legend li')].map((li) => li.textContent!.trim());
    expect(legend[0]).toBe('At expiry');
    expect(legend[1]).toContain('Today');
    expect(legend[2]).toMatch(/^On /);
    expect(el.textContent).toContain('Profit today at the current price: -$20.00.');
    // OPTVIEW-11: every payoff term explains itself on tap.
    const terms = [...el.querySelectorAll('app-help-tip button')].map((b) =>
      b.getAttribute('aria-label'),
    );
    for (const term of [
      'Cost to open',
      'Max loss',
      'Max gain',
      'Breakeven price',
      'Value before expiry',
    ]) {
      expect(terms).toContain(`What is ${term}?`);
    }
  });

  it('says why only the expiry line shows when a leg has no vol', () => {
    render({ ...PAYOFF, today: null, dated: null });
    expect(el.querySelector('path.line-today')).toBeNull();
    expect(el.querySelector('.legend')).toBeNull();
    expect(el.textContent).toContain('Only the expiry line shows');
  });
});
