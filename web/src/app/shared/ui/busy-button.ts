import { Directive, ElementRef, booleanAttribute, inject, input } from '@angular/core';

/**
 * A button that waits for its own request keeps its place: it says it is busy
 * (`aria-disabled`, `aria-busy`), ignores presses and keeps the focus. A
 * `disabled` button drops the focus to the page, so a keyboard or a screen
 * reader starts again from the top (WCAG 2.4.3).
 *
 *   <button type="button" class="btn" [appBusy]="saving()" (click)="save()">Save</button>
 *
 * Use it for "wait", and `[disabled]` for "not possible": both may stand on
 * one button (`[disabled]="!valid()" [appBusy]="saving()"`). A submit button
 * holds its form back too: a press, or Enter in a field, sends nothing twice.
 * A checkbox or a switch that saves at once takes it too: a press while it
 * waits changes nothing.
 */
@Directive({
  selector: 'button[appBusy], input[type=checkbox][appBusy]',
  host: {
    '[attr.aria-disabled]': "appBusy() ? 'true' : null",
    '[attr.aria-busy]': "appBusy() ? 'true' : null",
  },
})
export class BusyButton {
  readonly appBusy = input.required({ transform: booleanAttribute });

  constructor() {
    // Capture on the button itself runs before the page's own `(click)`.
    inject<ElementRef<HTMLElement>>(ElementRef).nativeElement.addEventListener(
      'click',
      (event) => {
        if (!this.appBusy()) return;
        event.preventDefault();
        event.stopImmediatePropagation();
      },
      { capture: true },
    );
  }
}
