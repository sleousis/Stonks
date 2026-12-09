import { TestBed } from '@angular/core/testing';

import { COPY } from '../shell/copy';
import { ComposerFooter } from './composer-footer';

function mount() {
  const f = TestBed.createComponent(ComposerFooter);
  f.detectChanges();
  return { f, el: f.nativeElement as HTMLElement };
}

describe('ComposerFooter', () => {
  it('spec 5.6: the More menu also opens the model list', () => {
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

  it('CHAT-PHONE-19: under 480 px More holds Expand, so the bar keeps room for the model name', () => {
    const { f, el } = mount();
    let asked = 0;
    f.componentInstance.expand.subscribe(() => asked++);
    el.querySelector<HTMLButtonElement>('.pill.more')!.click();
    f.detectChanges();
    const item = el.querySelector<HTMLButtonElement>('.menu .item.expand-item');
    expect(item?.textContent?.trim()).toBe(COPY['C-EXPAND-1'][0]);
    expect(item?.getAttribute('aria-pressed')).toBe('false');
    item!.click();
    f.detectChanges();
    expect(asked).toBe(1);
    expect(el.querySelector('.menu')).toBeNull();
    const css = Array.from(document.querySelectorAll('style'))
      .map((x) => x.textContent ?? '')
      .join('\n');
    expect(css).toMatch(/min-width:\s*481px\)\s*\{[^}]*\.expand-item[^{]*\{\s*display:\s*none/);
  });
});
