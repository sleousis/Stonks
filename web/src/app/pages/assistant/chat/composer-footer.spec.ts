import { TestBed } from '@angular/core/testing';

import { COPY } from '../shell/copy';
import { ComposerFooter } from './composer-footer';

function mount() {
  const f = TestBed.createComponent(ComposerFooter);
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement };
}

describe('ComposerFooter', () => {
  it('spec 5.6: under 480 px the More menu holds the model, since the bar has no room for it', () => {
    const { f, el } = mount();
    let asked = 0;
    f.componentInstance.model.subscribe(() => asked++);
    el.querySelector<HTMLButtonElement>('.pill.more')!.click();
    f.detectChanges();
    const items = Array.from(el.querySelectorAll<HTMLButtonElement>('.menu .item'));
    const model = items.find((b) => b.textContent?.trim() === COPY['C-FOOT-model']);
    expect(model).toBeTruthy();
    model!.click();
    f.detectChanges();
    expect(asked).toBe(1);
    expect(el.querySelector('.menu')).toBeNull();
  });
});
