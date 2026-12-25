import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, Injector, runInInjectionContext, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { CreatedObjectView } from '../../api/generated/types.gen';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { AssistantOrigin, assistantOrigins } from './assistant-origin';

const MADE: CreatedObjectView = {
  kind: 'price_alert',
  objectId: 'alr_1',
  conversationId: 'cnv_1',
  conversationTitle: 'Alerts for Apple',
  toolCallId: 'w1',
  createdAt: '2026-12-19T10:00:00+00:00',
};

@Component({
  imports: [AssistantOrigin],
  template: `<app-assistant-origin [origin]="origin" />`,
})
class Host {
  origin: CreatedObjectView | undefined = undefined;
}

describe('AssistantOrigin (CHAT-TOOL-10)', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('draws nothing for an object a person made', () => {
    const fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent.trim()).toBe('');
  });

  it('says Created by assistant and links back to the chat by name', () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.origin = MADE;
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('.by')?.textContent).toContain('Created by assistant');
    const link = el.querySelector('a') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe('/assistant/cnv_1');
    expect(link.textContent).toContain('Open the chat');
    expect(link.querySelector('.visually-hidden')?.textContent).toContain('Alerts for Apple');
  });

  it('reads one kind and keys the rows by object id', async () => {
    const injector = TestBed.inject(Injector);
    const map = runInInjectionContext(injector, () => assistantOrigins('price_alert'));
    TestBed.tick();
    const req = await nextRequest(http, '/api/assistant/created-objects');
    expect(req.request.urlWithParams).toContain('kind=price_alert');
    req.flush([MADE]);
    await tick();
    expect(map().get('alr_1')?.conversationId).toBe('cnv_1');
    expect(map().get('alr_2')).toBeUndefined();
  });

  it('keeps the last answer while it reads again', async () => {
    const injector = TestBed.inject(Injector);
    const seen = signal(1);
    const map = runInInjectionContext(injector, () => assistantOrigins('job', () => seen()));
    TestBed.tick();
    (await nextRequest(http, '/api/assistant/created-objects')).flush([{ ...MADE, kind: 'job' }]);
    await tick();
    expect(map().has('alr_1')).toBe(true);
    seen.set(2);
    TestBed.tick();
    const again = await nextRequest(http, '/api/assistant/created-objects');
    expect(map().has('alr_1')).toBe(true);
    again.flush([]);
    await tick();
    expect(map().size).toBe(0);
  });

  it('leaves every object without the line when the read fails', async () => {
    const injector = TestBed.inject(Injector);
    const map = runInInjectionContext(injector, () => assistantOrigins('job'));
    TestBed.tick();
    const req = await nextRequest(http, '/api/assistant/created-objects');
    req.flush({ detail: 'down' }, { status: 503, statusText: 'Unavailable' });
    await tick();
    expect(map().size).toBe(0);
  });
});
