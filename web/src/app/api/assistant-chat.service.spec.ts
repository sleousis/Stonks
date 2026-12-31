import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { nextRequest } from '../../testing/http';
import { AssistantChatService } from './assistant-chat.service';
import { provideApi } from './provide-api';

describe('AssistantChatService', () => {
  it('goes past the copies kept for reading offline only when it must be fresh', async () => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    const http = TestBed.inject(HttpTestingController);
    const chats = TestBed.inject(AssistantChatService);
    const url = '/api/assistant/conversations/cnv_1';

    void chats.detail('cnv_1', { limit: 40 });
    const opened = await nextRequest(http, url);
    expect(opened.request.headers.has('ngsw-bypass')).toBe(false);
    opened.flush({});

    void chats.detail('cnv_1', { limit: 40 }, { fresh: true });
    const corrected = await nextRequest(http, url);
    expect(corrected.request.headers.get('ngsw-bypass')).toBe('true');
    corrected.flush({});
    http.verify();
  });
});
