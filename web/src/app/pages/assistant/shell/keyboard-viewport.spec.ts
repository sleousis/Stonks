import { TestBed } from '@angular/core/testing';

import { KeyboardViewport, TYPING_ATTR } from './keyboard-viewport';

class FakeViewport extends EventTarget {
  height = 640;
  offsetTop = 0;
  resize(height: number): void {
    this.height = height;
    this.dispatchEvent(new Event('resize'));
  }
}

describe('KeyboardViewport', () => {
  let kv: KeyboardViewport;
  let host: HTMLElement;
  let vv: FakeViewport;

  beforeEach(() => {
    Object.defineProperty(window, 'innerHeight', { value: 640, configurable: true });
    TestBed.configureTestingModule({ providers: [KeyboardViewport] });
    kv = TestBed.inject(KeyboardViewport);
    host = document.createElement('div');
    host.innerHTML = '<textarea></textarea><button>b</button>';
    document.body.append(host);
    vv = new FakeViewport();
    kv.attach(host, vv);
  });

  afterEach(() => {
    kv.detach();
    host.remove();
  });

  it('CHAT-PHONE-3: the keyboard opening lifts the composer by its height', () => {
    vv.resize(340);
    expect(kv.open()).toBe(true);
    expect(kv.inset()).toBe(300);
    expect(host.style.getPropertyValue('--kb-inset')).toBe('300px');
    expect(host.hasAttribute('data-keyboard')).toBe(true);
    vv.resize(640);
    expect(kv.open()).toBe(false);
    expect(host.style.getPropertyValue('--kb-inset')).toBe('0px');
  });

  it('CHAT-PHONE-3: small changes (the URL bar) do not count as the keyboard', () => {
    vv.resize(590);
    expect(kv.open()).toBe(false);
  });

  it('CHAT-PHONE-15: rotation only changes the numbers; the host and its content stay', () => {
    const area = host.querySelector('textarea')!;
    area.value = 'half typed';
    Object.defineProperty(window, 'innerHeight', { value: 360, configurable: true });
    vv.resize(360);
    expect(host.querySelector('textarea')).toBe(area);
    expect(area.value).toBe('half typed');
  });

  it('spec 9.8: focus in the composer marks the page as typing, so the bottom nav steps aside', async () => {
    host.querySelector('textarea')!.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
    expect(document.documentElement.hasAttribute(TYPING_ATTR)).toBe(true);
    host.querySelector('textarea')!.dispatchEvent(new FocusEvent('focusout', { bubbles: true }));
    await new Promise((r) => setTimeout(r));
    expect(document.documentElement.hasAttribute(TYPING_ATTR)).toBe(false);
  });

  it('a slider, a tick or a date picker opens no keyboard, so the bottom nav stays', () => {
    for (const type of ['range', 'checkbox', 'date']) {
      const input = Object.assign(document.createElement('input'), { type });
      host.append(input);
      input.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
      expect(document.documentElement.hasAttribute(TYPING_ATTR), type).toBe(false);
    }
  });

  it('leaving the page clears the typing mark', () => {
    host.querySelector('textarea')!.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
    kv.detach();
    expect(document.documentElement.hasAttribute(TYPING_ATTR)).toBe(false);
  });
});
