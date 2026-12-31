import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { nextRequest, tick } from '../../../../../testing/http';
import type { Widget } from '../../../../api/assistant-events';
import { provideApi } from '../../../../api/provide-api';
import { FlowSuggestionWidget, acceptsFlowSuggestion } from './flow-suggestion-widget';

const widget = (data: unknown): Widget => ({
  toolCallId: 'c1',
  kind: 'flow_suggestion',
  version: 1,
  data,
  fallbackMarkdown: '',
});
const DATA = { id: 'prop_1', name: 'Dip', isNew: false, saidBack: 'A shorter RSI', missing: false };

describe('FlowSuggestionWidget (REQ-FLOW-AI-1)', () => {
  it('takes only a suggestion it can open', () => {
    expect(acceptsFlowSuggestion(widget(DATA))).toBe(true);
    expect(acceptsFlowSuggestion(widget({ ...DATA, id: '../admin' }))).toBe(false);
    expect(acceptsFlowSuggestion(widget(null))).toBe(false);
  });

  it('shows the changes and links to the drawing, with no Accept', async () => {
    TestBed.configureTestingModule({
      imports: [FlowSuggestionWidget],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    const controller = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(FlowSuggestionWidget);
    fixture.componentRef.setInput('widget', widget(DATA));
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    (await nextRequest(controller, '/api/studio/proposals/prop_1')).flush({
      status: 'accepted',
      missing: [],
      changes: Array.from({ length: 7 }, (_, n) => ({
        kind: 'changed',
        block: 'a',
        text: { en: `Change ${n}`, el: '' },
      })),
    });
    await tick(3);
    fixture.detectChanges();
    expect(el.textContent).toContain('A shorter RSI');
    expect(el.textContent).toContain('Accepted');
    expect(el.querySelectorAll('li').length).toBe(5);
    expect(el.textContent).toContain('And 2 more');
    expect(el.querySelector('a')!.getAttribute('href')).toBe('/studio/suggestion/prop_1');
    expect(el.querySelector('button')).toBeNull();
  });
});
