import { HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { CLOCK_TOLERANCE_MS, ServerClockService } from './server-clock';

const DEVICE = Date.parse('2026-12-15T09:00:00Z');

/** Countdowns count on the server's clock, not the phone's (REQ-UX-RESIL-10). */
describe('ServerClockService', () => {
  let clock: ServerClockService;
  let http: HttpClient;
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    clock = TestBed.inject(ServerClockService);
    clock.useDeviceClock(() => DEVICE);
    http = TestBed.inject(HttpClient);
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  function answer(url: string, date: number, headers: Record<string, string> = {}): void {
    http.get(url).subscribe();
    controller
      .expectOne(url)
      .flush({}, { headers: { Date: new Date(date).toUTCString(), ...headers } });
  }

  it('trusts the device until an answer says otherwise', () => {
    expect(clock.offsetMs()).toBe(0);
    expect(clock.now()).toBe(DEVICE);
  });

  it("learns a phone clock that is minutes off from an API answer's Date", () => {
    answer('/api/health', DEVICE + 7 * 60_000);
    expect(Math.abs(clock.now() - (DEVICE + 7 * 60_000))).toBeLessThanOrEqual(1000);
    answer('/api/health', DEVICE - 3 * 60_000);
    expect(Math.abs(clock.now() - (DEVICE - 3 * 60_000))).toBeLessThanOrEqual(1000);
  });

  it('keeps the clock still for a difference the network or whole seconds explain', () => {
    answer('/api/health', DEVICE + CLOCK_TOLERANCE_MS - 1000);
    expect(clock.offsetMs()).toBe(0);
  });

  it('ignores answers a cache kept and answers from other hosts', () => {
    answer('/api/assistant/conversations', DEVICE - 3_600_000);
    answer('/api/health', DEVICE - 3_600_000, { Age: '3600' });
    answer('https://example.com/api/x', DEVICE - 3_600_000);
    expect(clock.offsetMs()).toBe(0);
  });

  it('ignores a missing or broken Date', () => {
    clock.observe(null);
    clock.observe('not a date');
    expect(clock.offsetMs()).toBe(0);
  });
});
