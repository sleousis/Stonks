import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { nextRequest, tick } from '../../../testing/http';
import { DataCredit } from './data-credit';

describe('DataCredit', () => {
  const canRead = signal(true);

  function create() {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: SessionService, useValue: { canRead } },
      ],
    });
    const fixture = TestBed.createComponent(DataCredit);
    fixture.detectChanges();
    return { fixture, http: TestBed.inject(HttpTestingController) };
  }

  async function shown(sources: object[]): Promise<string> {
    canRead.set(true);
    const { fixture, http } = create();
    const req = await nextRequest(http, '/api/sources');
    // Silent: the footer never toasts an error.
    expect(req.request.headers.keys().length).toBeGreaterThan(0);
    req.flush(sources);
    await tick(5);
    fixture.detectChanges();
    return fixture.nativeElement.textContent.trim();
  }

  it('names the provider the prices come from (REQ-QUAL-COMP-4)', async () => {
    const text = await shown([
      { id: 'eodhd', default: true, configured: true },
      { id: 'yahoo', default: false, configured: true },
    ]);
    expect(text).toBe('Market data: EODHD');
  });

  it('shows nothing while the default provider is not set up', async () => {
    const text = await shown([{ id: 'eodhd', default: true, configured: false }]);
    expect(text).toBe('');
  });

  it('asks nothing while nobody who may read is signed in', async () => {
    canRead.set(false);
    const { fixture, http } = create();
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
    expect(fixture.nativeElement.textContent.trim()).toBe('');
  });
});
