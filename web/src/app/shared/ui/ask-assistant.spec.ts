import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { AssistantBeside } from '../../core/assistant/assistant-beside.service';
import { FeatureFlagsService } from '../../core/features/feature-flags.service';
import { AskAssistant } from './ask-assistant';

function setup(on = true) {
  const flag = signal(on);
  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      { provide: FeatureFlagsService, useValue: { on: () => flag() } },
    ],
  });
  const f = TestBed.createComponent(AskAssistant);
  f.componentRef.setInput('kind', 'strategy');
  f.componentRef.setInput('itemId', 'momentum');
  f.componentRef.setInput('label', 'Momentum');
  f.detectChanges();
  const el = f.nativeElement as HTMLElement;
  return { f, panel: TestBed.inject(AssistantBeside), button: () => el.querySelector('button') };
}

describe('AskAssistant', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('CHAT-PHONE-16: is no expanding button where it goes to the assistant page', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    expect(setup().button()!.hasAttribute('aria-expanded')).toBe(false);
  });

  it('CHAT-CONV-13: opens the assistant about the page and says whether it is open', () => {
    const { f, panel, button } = setup();
    expect(button()!.getAttribute('aria-expanded')).toBe('false');
    button()!.click();
    f.detectChanges();
    expect(panel.shown()).toBe(true);
    expect(panel.item()).toEqual({ kind: 'strategy', id: 'momentum', label: 'Momentum' });
    expect(button()!.getAttribute('aria-expanded')).toBe('true');
    button()!.click();
    f.detectChanges();
    expect(panel.shown()).toBe(false);
  });

  it('CHAT-CONV-13: the item goes when the page goes', () => {
    const { f, panel } = setup();
    f.componentRef.setInput('itemId', 'value');
    f.detectChanges();
    expect(panel.item()?.id).toBe('value');
    f.destroy();
    expect(panel.item()).toBeNull();
  });

  it('is hidden when the server has no model to talk to', () => {
    expect(setup(false).button()).toBeNull();
  });
});
