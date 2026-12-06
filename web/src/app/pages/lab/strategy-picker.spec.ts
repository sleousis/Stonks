import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { BUY_AND_HOLD, CATALOG, MOMENTUM } from '../../../testing/lab-fixtures';
import { StrategyPicker } from './strategy-picker';

describe('StrategyPicker', () => {
  let fixture: ComponentFixture<StrategyPicker>;
  let el: HTMLElement;

  function render(inline: boolean, value = BUY_AND_HOLD.class_path): void {
    TestBed.configureTestingModule({ imports: [StrategyPicker] });
    fixture = TestBed.createComponent(StrategyPicker);
    fixture.componentRef.setInput('classes', CATALOG);
    fixture.componentRef.setInput('value', value);
    fixture.componentRef.setInput('inline', inline);
    fixture.detectChanges();
    el = fixture.nativeElement;
  }

  const buttons = () => [...el.querySelectorAll('button')].map((b) => b.textContent!.trim());

  it('folds to the picked card with Change by default', () => {
    render(false);
    expect(el.querySelector('input.search')).toBeNull();
    expect(buttons()).toContain('Change');
  });

  it('inline: the search stays at the top with no Change button (ux-ease flow 4)', () => {
    render(true);
    expect(el.querySelector('input.search')).not.toBeNull();
    expect(buttons()).not.toContain('Change');
    expect(buttons().some((b) => b.startsWith('Keep'))).toBe(false);
    // Picking keeps the list open and the search in place: one tap picks.
    el.querySelector<HTMLInputElement>(`input[value="${MOMENTUM.class_path}"]`)!.click();
    fixture.detectChanges();
    expect(fixture.componentInstance.value()).toBe(MOMENTUM.class_path);
    expect(el.querySelector('input.search')).not.toBeNull();
    expect(el.querySelector('.option.selected .name')!.textContent).toBe('Momentum');
  });
});
