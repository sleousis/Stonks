import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { BusyButton } from './busy-button';

@Component({
  imports: [BusyButton],
  template: `
    <form (submit)="$event.preventDefault(); sent = sent + 1">
      <button type="button" id="save" [appBusy]="busy()" (click)="saved = saved + 1">
        <span>Save</span>
      </button>
      <button id="send" [appBusy]="busy()">Send</button>
      <label
        ><input type="checkbox" id="mute" [appBusy]="busy()" (change)="changed = changed + 1" />
        Mute</label
      >
    </form>
  `,
})
class Host {
  readonly busy = signal(false);
  saved = 0;
  sent = 0;
  changed = 0;
}

describe('BusyButton', () => {
  function render() {
    const fixture = TestBed.createComponent(Host);
    document.body.appendChild(fixture.nativeElement);
    fixture.detectChanges();
    const button = (id: string) =>
      (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(`#${id}`)!;
    return { fixture, host: fixture.componentInstance, button };
  }

  it('is a plain button while nothing runs', () => {
    const { host, button } = render();
    expect(button('save').hasAttribute('aria-disabled')).toBe(false);
    expect(button('save').hasAttribute('aria-busy')).toBe(false);
    button('save').click();
    button('send').click();
    expect([host.saved, host.sent]).toEqual([1, 1]);
  });

  it('says it is busy, ignores presses and keeps the focus', () => {
    const { fixture, host, button } = render();
    button('save').focus();
    host.busy.set(true);
    fixture.detectChanges();
    expect(button('save').getAttribute('aria-disabled')).toBe('true');
    expect(button('save').getAttribute('aria-busy')).toBe('true');
    expect(button('save').disabled).toBe(false);
    expect(document.activeElement).toBe(button('save'));
    button('save').click();
    button('save').querySelector('span')!.click();
    expect(host.saved).toBe(0);
  });

  it('keeps a checkbox as it is while it saves, from the box and from its label', () => {
    const { fixture, host } = render();
    const box = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>('#mute')!;
    box.click();
    expect([box.checked, host.changed]).toEqual([true, 1]);
    host.busy.set(true);
    fixture.detectChanges();
    box.click();
    box.closest('label')!.click();
    expect([box.checked, host.changed]).toEqual([true, 1]);
    expect(box.getAttribute('aria-disabled')).toBe('true');
  });

  it('holds back the form of a submit button', () => {
    const { fixture, host, button } = render();
    host.busy.set(true);
    fixture.detectChanges();
    button('send').click();
    expect(host.sent).toBe(0);
    host.busy.set(false);
    fixture.detectChanges();
    button('send').click();
    expect(host.sent).toBe(1);
  });
});
