import { HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, DestroyRef } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { SILENT_HEADERS } from '../http/interceptors';
import { ActionFeedbackService, WORKING_ATTR } from './action-feedback.service';

@Component({ template: 'slow' })
class SlowPage {}

describe('ActionFeedbackService (REQ-UX-PERF-4)', () => {
  let svc: ActionFeedbackService;
  let http: HttpClient;
  let controller: HttpTestingController;
  let button: HTMLButtonElement;
  let open: (ok: boolean) => void;

  beforeEach(() => {
    vi.useFakeTimers();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([
          {
            path: 'slow',
            component: SlowPage,
            canActivate: [() => new Promise<boolean>((r) => (open = r))],
          },
        ]),
        ...provideApi(),
        provideHttpClientTesting(),
      ],
    });
    svc = TestBed.inject(ActionFeedbackService);
    svc.watch(TestBed.inject(DestroyRef));
    http = TestBed.inject(HttpClient);
    controller = TestBed.inject(HttpTestingController);
    button = document.createElement('button');
    button.innerHTML = '<span> Save  changes </span>';
    document.body.append(button);
  });

  afterEach(() => {
    button.remove();
    TestBed.resetTestingModule();
    vi.useRealTimers();
  });

  it('marks the tapped button as soon as its request starts, and says what runs after 1 s', async () => {
    button.querySelector('span')!.click();
    http.post('/api/x', {}).subscribe();
    expect(button.hasAttribute(WORKING_ATTR)).toBe(true);
    expect(svc.saying()).toBeNull();
    await vi.advanceTimersByTimeAsync(1_000);
    expect(svc.saying()).toBe('Save changes');
    controller.expectOne('/api/x').flush({});
    expect(button.hasAttribute(WORKING_ATTR)).toBe(false);
    expect(svc.saying()).toBeNull();
  });

  it('keeps the mark until the last of two requests ends', () => {
    button.click();
    http.post('/api/a', {}).subscribe();
    http.post('/api/b', {}).subscribe();
    controller.expectOne('/api/a').flush({});
    expect(button.hasAttribute(WORKING_ATTR)).toBe(true);
    controller.expectOne('/api/b').flush({});
    expect(button.hasAttribute(WORKING_ATTR)).toBe(false);
  });

  it('leaves background calls and late reads alone', async () => {
    button.click();
    http.post('/api/quiet', {}, { headers: SILENT_HEADERS }).subscribe();
    await vi.advanceTimersByTimeAsync(200);
    http.get('/api/read').subscribe();
    expect(button.hasAttribute(WORKING_ATTR)).toBe(false);
    controller.expectOne('/api/quiet').flush({});
    controller.expectOne('/api/read').flush({});
  });

  it('shows a page on its way, and says so after 1 s', async () => {
    const done = TestBed.inject(Router).navigateByUrl('/slow');
    await vi.advanceTimersByTimeAsync(0);
    expect(svc.opening()).toBe(true);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(svc.saying()).toBe('Opening the page');
    open(true);
    await done;
    expect(svc.opening()).toBe(false);
    expect(svc.saying()).toBeNull();
  });
});
