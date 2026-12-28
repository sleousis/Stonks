import { ChangeDetectionStrategy, Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';

import { KeptPage } from './kept-page';
import { Sheet, TypedConfirm, typedMatches } from './sheet';

@Component({
  selector: 'app-host',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Sheet, TypedConfirm],
  template: `
    <app-sheet [open]="open()" labelledBy="t" describedBy="m" (dismiss)="dismissed = dismissed + 1">
      <form class="sheet-form">
        <h2 id="t">Title</h2>
        <p id="m" class="sheet-message">Message</p>
        <app-typed-confirm inputId="typed" phrase="override" [(value)]="typed" />
      </form>
    </app-sheet>
  `,
})
class Host {
  readonly open = signal(false);
  readonly typed = signal('');
  dismissed = 0;
}

describe('Sheet', () => {
  it('opens and closes its dialog with the open input', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const dialog = (fixture.nativeElement as HTMLElement).querySelector('dialog')!;
    const showModal = vi.fn(() => dialog.setAttribute('open', ''));
    const close = vi.fn(() => dialog.removeAttribute('open'));
    Object.assign(dialog, { showModal, close });

    fixture.componentInstance.open.set(true);
    await fixture.whenStable();
    expect(showModal).toHaveBeenCalledTimes(1);
    expect(dialog.getAttribute('aria-labelledby')).toBe('t');
    expect(dialog.getAttribute('aria-describedby')).toBe('m');

    fixture.componentInstance.open.set(false);
    await fixture.whenStable();
    expect(close).toHaveBeenCalledTimes(1);
  });

  it('opens again when the browser closes it while the host keeps it open', async () => {
    // A second Escape or back gesture closes a dialog even when cancel is prevented.
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const dialog = (fixture.nativeElement as HTMLElement).querySelector('dialog')!;
    const showModal = vi.fn(() => dialog.setAttribute('open', ''));
    const close = vi.fn(() => dialog.removeAttribute('open'));
    Object.assign(dialog, { showModal, close });
    fixture.componentInstance.open.set(true);
    await fixture.whenStable();
    dialog.removeAttribute('open');
    dialog.dispatchEvent(new Event('close'));
    await fixture.whenStable();
    expect(dialog.hasAttribute('open')).toBe(true);
    expect(fixture.componentInstance.dismissed).toBe(1);
  });

  it('stays closed after a browser close the host agrees with', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const dialog = (fixture.nativeElement as HTMLElement).querySelector('dialog')!;
    Object.assign(dialog, {
      showModal: vi.fn(() => dialog.setAttribute('open', '')),
      close: vi.fn(() => dialog.removeAttribute('open')),
    });
    fixture.componentInstance.open.set(true);
    await fixture.whenStable();
    dialog.removeAttribute('open');
    fixture.componentInstance.open.set(false);
    dialog.dispatchEvent(new Event('close'));
    await fixture.whenStable();
    expect(dialog.hasAttribute('open')).toBe(false);
  });

  it('reports Escape as dismiss instead of closing on its own', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const dialog = (fixture.nativeElement as HTMLElement).querySelector('dialog')!;
    const event = new Event('cancel', { cancelable: true });
    dialog.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    expect(fixture.componentInstance.dismissed).toBe(1);
  });

  describe('focus (REQ-UX-A11Y-11, REQ-PORT-UX-11)', () => {
    function mount() {
      const opener = document.createElement('button');
      opener.textContent = 'Opener';
      document.body.append(opener);
      const fixture = TestBed.createComponent(Host);
      document.body.append(fixture.nativeElement);
      opener.focus();
      const dialog = (fixture.nativeElement as HTMLElement).querySelector('dialog')!;
      const showModal = vi.fn(() => dialog.setAttribute('open', ''));
      const close = vi.fn(() => dialog.removeAttribute('open'));
      Object.assign(dialog, { showModal, close });
      return { fixture, dialog, opener };
    }

    it('keeps Tab inside the open sheet, both ways round', async () => {
      const { fixture, dialog, opener } = mount();
      fixture.componentInstance.open.set(true);
      await fixture.whenStable();
      const input = dialog.querySelector<HTMLInputElement>('#typed')!;
      input.focus();
      // The only control is both first and last: Tab and Shift+Tab stay on it.
      const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
      input.dispatchEvent(tab);
      expect(tab.defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(input);
      const back = new KeyboardEvent('keydown', {
        key: 'Tab',
        shiftKey: true,
        bubbles: true,
        cancelable: true,
      });
      input.dispatchEvent(back);
      expect(back.defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(input);
      opener.remove();
    });

    it('gives focus back to the control that opened it when it closes', async () => {
      const { fixture, dialog, opener } = mount();
      fixture.componentInstance.open.set(true);
      await fixture.whenStable();
      dialog.querySelector<HTMLInputElement>('#typed')!.focus();
      fixture.componentInstance.open.set(false);
      await fixture.whenStable();
      expect(document.activeElement).toBe(opener);
      opener.remove();
    });

    it('finds a busy opener the browser took focus from, and waits for it (REQ-ACCT-UX-10)', async () => {
      const { fixture, opener } = mount();
      // The button starts its request: disabled, and a browser drops its focus.
      opener.blur();
      opener.disabled = true;
      fixture.componentInstance.open.set(true);
      await fixture.whenStable();
      fixture.componentInstance.open.set(false);
      await fixture.whenStable();
      expect(document.activeElement).not.toBe(opener);
      opener.disabled = false;
      await vi.waitFor(() => expect(document.activeElement).toBe(opener));
      opener.remove();
    });

    it('never takes focus back once the person moved on', async () => {
      const { fixture, opener } = mount();
      const other = document.createElement('input');
      document.body.append(other);
      opener.blur();
      opener.disabled = true;
      fixture.componentInstance.open.set(true);
      await fixture.whenStable();
      fixture.componentInstance.open.set(false);
      await fixture.whenStable();
      other.focus();
      opener.disabled = false;
      await new Promise((r) => setTimeout(r));
      expect(document.activeElement).toBe(other);
      opener.remove();
      other.remove();
    });

    it('returns to a clicked button that never had focus, as in Safari', async () => {
      const { fixture, opener } = mount();
      opener.blur();
      opener.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      fixture.componentInstance.open.set(true);
      await fixture.whenStable();
      fixture.componentInstance.open.set(false);
      await fixture.whenStable();
      expect(document.activeElement).toBe(opener);
      opener.remove();
    });
  });

  it('binds the typed confirmation both ways and labels it with the phrase', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('label[for="typed"]')?.textContent).toContain('override');
    const input = el.querySelector<HTMLInputElement>('#typed')!;
    input.value = 'overr';
    input.dispatchEvent(new Event('input'));
    expect(fixture.componentInstance.typed()).toBe('overr');
  });
});

describe('typedMatches', () => {
  it('matches the exact phrase, ignoring surrounding spaces', () => {
    expect(typedMatches('override', ' override ')).toBe(true);
    expect(typedMatches('override', 'Override')).toBe(false);
    expect(typedMatches(undefined, '')).toBe(true);
  });
});

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [KeptPage, Host],
  template: `<div [appKeptPage]="away()"><app-host /></div>`,
})
class PageWithSheet {
  readonly away = signal(false);
}

describe('Sheet on a page that is out of sight (REQ-UX-RESIL-1)', () => {
  it('leaves the screen free while offline, and comes back open with what was typed', async () => {
    const fixture = TestBed.createComponent(PageWithSheet);
    await fixture.whenStable();
    const host = fixture.debugElement.query(By.directive(Host)).componentInstance as Host;
    const dialog = (fixture.nativeElement as HTMLElement).querySelector('dialog')!;
    // As a browser does it: closing reports itself a task later.
    const close = vi.fn(() => {
      dialog.removeAttribute('open');
      setTimeout(() => dialog.dispatchEvent(new Event('close')));
    });
    Object.assign(dialog, { showModal: vi.fn(() => dialog.setAttribute('open', '')), close });
    host.open.set(true);
    host.typed.set('overr');
    await fixture.whenStable();
    expect(dialog.hasAttribute('open')).toBe(true);

    // An open modal dialog would block Stop trading and the menu under a hidden page.
    fixture.componentInstance.away.set(true);
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r, 5));
    expect(dialog.hasAttribute('open')).toBe(false);
    expect(host.dismissed).toBe(0);

    fixture.componentInstance.away.set(false);
    await fixture.whenStable();
    expect(dialog.hasAttribute('open')).toBe(true);
    expect(dialog.querySelector<HTMLInputElement>('#typed')!.value).toBe('overr');
    expect(host.dismissed).toBe(0);
  });
});
