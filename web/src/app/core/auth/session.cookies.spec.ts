import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SessionService } from './session.service';

/** REQ-ACCT-SESS-10: the CSRF cookie's name depends on `cookie_secure`. */
describe('SessionService CSRF cookie', () => {
  let cookies = '';

  beforeEach(() => {
    vi.spyOn(document, 'cookie', 'get').mockImplementation(() => cookies);
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
  });

  afterEach(() => vi.restoreAllMocks());

  it('prefers the __Host- cookie over a plain one left behind', () => {
    cookies = 'stonks_csrf=old; __Host-stonks_csrf=new';
    expect(TestBed.inject(SessionService).csrfToken()).toBe('new');
  });

  it('reads the plain name when secure cookies are off', () => {
    cookies = 'stonks_csrf=plain';
    expect(TestBed.inject(SessionService).csrfToken()).toBe('plain');
  });

  it('is null without either', () => {
    cookies = '';
    expect(TestBed.inject(SessionService).csrfToken()).toBeNull();
  });
});
