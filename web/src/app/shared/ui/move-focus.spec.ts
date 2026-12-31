import { Component, inject, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { MoveFocus } from './move-focus';

@Component({
  template: `
    <main>
      <h1>Page</h1>
      <h2 id="list">Rows</h2>
      @if (row()) {
        <button id="delete">Delete</button>
      }
      <button id="other">Other</button>
    </main>
  `,
})
class Host {
  readonly focus = inject(MoveFocus);
  readonly row = signal(true);
}

describe('MoveFocus', () => {
  async function render() {
    const fixture = TestBed.createComponent(Host);
    document.body.appendChild(fixture.nativeElement);
    fixture.detectChanges();
    const at = (css: string) =>
      (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>(css)!;
    return { fixture, host: fixture.componentInstance, at };
  }

  it('gives the lost focus of a removed button to the place it is told', async () => {
    const { fixture, host, at } = await render();
    at('#delete').focus();
    host.row.set(false);
    host.focus.to(() => at('#list'));
    await fixture.whenStable();
    expect(document.activeElement).toBe(at('#list'));
    // Only for this visit: Tab must not stop on a heading later.
    at('#other').focus();
    expect(at('#list').hasAttribute('tabindex')).toBe(false);
  });

  it('goes to the page title when there is no better place', async () => {
    const { fixture, host, at } = await render();
    at('#delete').focus();
    host.row.set(false);
    host.focus.to(() => null);
    await fixture.whenStable();
    expect(document.activeElement).toBe(at('h1'));
  });

  it('leaves someone who moved on where they are', async () => {
    const { fixture, host, at } = await render();
    at('#other').focus();
    host.row.set(false);
    host.focus.to(() => at('#list'));
    await fixture.whenStable();
    expect(document.activeElement).toBe(at('#other'));
  });
});
