import { HttpClient, HttpHeaders, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { IDEMPOTENCY_HEADER, idempotencyInterceptor, newIdempotencyKey } from './interceptors';

describe('idempotency interceptor (REQ-API-WRITE-2)', () => {
  let http: HttpClient;
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withInterceptors([idempotencyInterceptor])),
        provideHttpClientTesting(),
      ],
    });
    http = TestBed.inject(HttpClient);
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  it('sends a fresh key with every API POST', () => {
    http.post('/api/portfolios', {}).subscribe();
    http.post('/api/portfolios', {}).subscribe();
    const [first, second] = controller.match('/api/portfolios');
    const a = first.request.headers.get(IDEMPOTENCY_HEADER);
    const b = second.request.headers.get(IDEMPOTENCY_HEADER);
    expect(a).toMatch(/^[0-9a-f]{32}$/);
    expect(b).toMatch(/^[0-9a-f]{32}$/);
    expect(a).not.toBe(b);
    first.flush({});
    second.flush({});
  });

  it('keeps a key the caller set', () => {
    const headers = new HttpHeaders({ [IDEMPOTENCY_HEADER]: 'order-1' });
    http.post('/api/orders', {}, { headers }).subscribe();
    const req = controller.expectOne('/api/orders');
    expect(req.request.headers.get(IDEMPOTENCY_HEADER)).toBe('order-1');
    req.flush({});
  });

  it('leaves reads, other methods and other origins alone', () => {
    http.get('/api/portfolios').subscribe();
    http.delete('/api/portfolios/pf_1').subscribe();
    http.post('https://example.com/api/x', {}).subscribe();
    for (const url of ['/api/portfolios', '/api/portfolios/pf_1', 'https://example.com/api/x']) {
      const req = controller.expectOne(url);
      expect(req.request.headers.has(IDEMPOTENCY_HEADER)).toBe(false);
      req.flush({});
    }
  });

  it('makes keys without a secure context', () => {
    expect(newIdempotencyKey()).toMatch(/^[0-9a-f]{32}$/);
  });
});
