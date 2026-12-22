import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { SuggestedOrder } from '../../../../api/assistant-events';
import { order } from '../testing';
import { SuggestedOrderCard } from './suggested-order-card';

function card(o: SuggestedOrder): HTMLElement {
  TestBed.configureTestingModule({ providers: [provideRouter([])] });
  const f = TestBed.createComponent(SuggestedOrderCard);
  f.componentRef.setInput('order', o);
  f.detectChanges();
  return f.nativeElement as HTMLElement;
}

describe('SuggestedOrderCard sides (CHAT-GENUI-18)', () => {
  afterEach(() => TestBed.resetTestingModule());

  it('gives buy and sell the same colour weight', () => {
    const buy = card(order({ side: 'buy' })).querySelector('.instrument .tag')!;
    TestBed.resetTestingModule();
    const sell = card(order({ side: 'sell' })).querySelector('.instrument .tag')!;
    expect(buy.hasAttribute('data-even')).toBe(true);
    expect(sell.hasAttribute('data-even')).toBe(true);
    expect(buy.className).toBe(sell.className);
    expect(buy.textContent).toContain('B');
    expect(sell.textContent).toContain('S');
  });
});
