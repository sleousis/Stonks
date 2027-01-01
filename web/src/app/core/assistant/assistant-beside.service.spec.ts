import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { AssistantBeside, type PageItem } from './assistant-beside.service';
import { BesideShown } from './beside-shown';

@Component({ template: '' })
class Stub {}

const AAPL: PageItem = { kind: 'ticker', id: 'AAPL.US', label: 'AAPL.US' };
const MSFT: PageItem = { kind: 'ticker', id: 'MSFT.US', label: 'MSFT.US' };

function setup(wide = true) {
  let change: () => void = () => undefined;
  const media = {
    matches: wide,
    addEventListener: (_: string, fn: () => void) => (change = fn),
    removeEventListener: () => undefined,
  };
  vi.stubGlobal('matchMedia', () => media);
  TestBed.configureTestingModule({ providers: [provideRouter([{ path: '**', component: Stub }])] });
  const resize = (matches: boolean) => {
    media.matches = matches;
    change();
  };
  return { panel: TestBed.inject(AssistantBeside), router: TestBed.inject(Router), resize };
}

describe('AssistantBeside', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('CHAT-CONV-13: opens beside the page, keeps its chat for the same item and starts anew for another', () => {
    const { panel } = setup();
    expect(panel.shown()).toBe(false);
    panel.ask(AAPL);
    expect(panel.shown()).toBe(true);
    panel.chatId.set('cnv_1');
    panel.close();
    panel.ask(AAPL);
    expect(panel.chatId()).toBe('cnv_1');
    panel.ask(MSFT);
    expect(panel.chatId()).toBeNull();
  });

  it('CHAT-CONV-13: knows the item of the page on screen, whichever page went last', () => {
    const { panel } = setup();
    const leaveApple = panel.offer(AAPL);
    const leaveMicrosoft = panel.offer(MSFT);
    leaveApple();
    expect(panel.item()?.id).toBe('MSFT.US');
    leaveMicrosoft();
    expect(panel.item()).toBeNull();
  });

  it('CHAT-A11Y-4: closing gives the focus back to the button that opened it', () => {
    const { panel } = setup();
    const button = document.body.appendChild(document.createElement('button'));
    panel.ask(AAPL, button);
    panel.close();
    expect(document.activeElement).toBe(button);
    button.remove();
  });

  it('CHAT-PHONE-16: a phone has no room beside a page, so the assistant page opens with the item', async () => {
    const { panel, router } = setup(false);
    panel.ask(AAPL);
    await vi.waitFor(() => expect(router.url).toBe('/assistant'));
    expect(panel.shown()).toBe(false);
    expect(panel.carried()).toEqual(AAPL);
  });

  it('CHAT-PHONE-16: steps aside below 768 px and on the assistant page, and comes back', async () => {
    const { panel, router, resize } = setup();
    panel.ask(AAPL);
    resize(false);
    expect(panel.shown()).toBe(false);
    resize(true);
    expect(panel.shown()).toBe(true);
    await router.navigateByUrl('/assistant/cnv_1');
    expect(panel.shown()).toBe(false);
    await router.navigateByUrl('/charts/AAPL.US');
    expect(panel.shown()).toBe(true);
  });

  it('tells the shell when to make room', () => {
    const { panel } = setup();
    const room = TestBed.inject(BesideShown);
    TestBed.tick();
    expect(room.on()).toBe(false);
    panel.ask(AAPL);
    TestBed.tick();
    expect(room.on()).toBe(true);
    panel.close();
    TestBed.tick();
    expect(room.on()).toBe(false);
  });

  it('opens the same chat on its own page', async () => {
    const { panel, router } = setup();
    panel.ask(AAPL);
    panel.chatId.set('cnv_1');
    panel.openPage();
    await vi.waitFor(() => expect(router.url).toBe('/assistant/cnv_1'));
    await router.navigateByUrl('/');
    expect(panel.shown()).toBe(false);
  });
});
