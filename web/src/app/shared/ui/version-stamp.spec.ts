import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { nextRequest, tick } from '../../../testing/http';
import { VersionStamp } from './version-stamp';

describe('VersionStamp', () => {
  const canRead = signal(true);

  function create() {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: SessionService, useValue: { canRead } },
      ],
    });
    const fixture = TestBed.createComponent(VersionStamp);
    fixture.detectChanges();
    return { fixture, http: TestBed.inject(HttpTestingController) };
  }

  it('shows the version, commit and pull request this server runs', async () => {
    canRead.set(true);
    const { fixture, http } = create();
    (await nextRequest(http, '/api/deploys/version')).flush({
      version: '1.0.0',
      sha: 'abcdef1234567',
      short_sha: 'abcdef1',
      pr: 112,
      title: 'Faster ticks',
      source: 'release',
    });
    await tick(5);
    fixture.detectChanges();
    const span = fixture.nativeElement.querySelector('span');
    expect(span.textContent.trim()).toBe('Stonks 1.0.0 · abcdef1 (#112)');
    expect(span.getAttribute('title')).toBe('Faster ticks');
  });

  it('asks nothing while nobody who may read is signed in', async () => {
    canRead.set(false);
    const { fixture, http } = create();
    await tick(5);
    expect(http.match(() => true)).toHaveLength(0);
    expect(fixture.nativeElement.textContent.trim()).toBe('');
  });
});
