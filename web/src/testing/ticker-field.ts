import type { ComponentFixture } from '@angular/core/testing';
import { By } from '@angular/platform-browser';

import { TickerInput } from '../app/shared/ui/ticker-input/ticker-input';

/** The `<app-ticker-input>` whose idPrefix is `prefix`, or null. */
export function tickerField(
  fixture: ComponentFixture<unknown>,
  prefix: string,
): TickerInput | null {
  const de = fixture.debugElement
    .queryAll(By.directive(TickerInput))
    .find((d) => d.query(By.css(`#${prefix}-input`)));
  return (de?.componentInstance as TickerInput | undefined) ?? null;
}

/**
 * Set a ticker field the way a person does when they pick names: the field
 * emits canonical ids, so the page under test sees exactly what it would
 * after suggestions or "Add from". The field's own typing is tested in
 * `ticker-input.spec.ts`.
 */
export function setTickers(
  fixture: ComponentFixture<unknown>,
  prefix: string,
  tickers: readonly string[],
): void {
  const field = tickerField(fixture, prefix);
  if (!field) throw new Error(`No ticker field #${prefix}-input`);
  field.tickersChange.emit([...tickers]);
  fixture.detectChanges();
}

/** Typed codes that matched no instrument, as the field reports them. */
export function setUnresolved(
  fixture: ComponentFixture<unknown>,
  prefix: string,
  codes: readonly string[],
): void {
  const field = tickerField(fixture, prefix);
  if (!field) throw new Error(`No ticker field #${prefix}-input`);
  field.unresolvedChange.emit([...codes]);
  fixture.detectChanges();
}

/** The ids shown as chips in a ticker field. */
export function tickerChips(root: HTMLElement, prefix: string): string[] {
  const input = root.querySelector(`#${prefix}-input`);
  const field = input?.closest('app-ticker-input');
  return [...(field?.querySelectorAll('.ti-chip:not(.ti-chip-unknown) .ti-chip-id') ?? [])].map(
    (n) => n.textContent?.trim() ?? '',
  );
}

/**
 * The form's own submit button. A ticker field holds small forms of its own
 * (Add from, Save as list), so `querySelector('button[type="submit"]')`
 * would find theirs first.
 */
export function submitButton(root: ParentNode, scope = ''): HTMLButtonElement {
  const found = [...root.querySelectorAll<HTMLButtonElement>(`${scope}button[type="submit"]`)].find(
    (b) => !b.closest('app-ticker-input'),
  );
  if (!found) throw new Error(`No submit button${scope ? ` in ${scope.trim()}` : ''}`);
  return found;
}
