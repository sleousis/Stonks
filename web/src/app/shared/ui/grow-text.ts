import { Directive, ElementRef, afterRenderEffect, inject, input } from '@angular/core';

/**
 * A text area as tall as its text, so nothing scrolls out of sight while you
 * write on a phone (REQ-BOOKS-PERF-2). Pass the text it shows:
 *
 *   <textarea [appGrowText]="text()" [value]="text()"></textarea>
 *
 * It stops at 60% of the screen and scrolls from there.
 */
@Directive({
  selector: 'textarea[appGrowText]',
  host: { style: 'max-height: 60dvh; overflow-y: auto' },
})
export class GrowText {
  readonly appGrowText = input.required<string>();
  private readonly el = inject<ElementRef<HTMLTextAreaElement>>(ElementRef).nativeElement;

  constructor() {
    afterRenderEffect(() => {
      this.appGrowText();
      this.el.style.height = 'auto';
      const border = this.el.offsetHeight - this.el.clientHeight;
      // Hidden or not laid out: keep the natural height.
      if (this.el.scrollHeight > 0) this.el.style.height = `${this.el.scrollHeight + border}px`;
    });
  }
}
