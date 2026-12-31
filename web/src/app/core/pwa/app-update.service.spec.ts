import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { SwUpdate } from '@angular/service-worker';
import { Subject } from 'rxjs';

import { ToastService } from '../notify/toast.service';
import {
  AppUpdateService,
  RELOAD_NOTICE_MS,
  RELOAD_PAGE,
  RELOAD_RETRY_MS,
  UPDATE_CHECK_MS,
} from './app-update.service';
import { UnsavedWorkService } from './unsaved-work.service';

describe('AppUpdateService', () => {
  let versionUpdates: Subject<{ type: string }>;
  let unrecoverable: Subject<{ type: string; reason: string }>;
  let sw: {
    isEnabled: boolean;
    versionUpdates: Subject<{ type: string }>;
    unrecoverable: Subject<{ type: string; reason: string }>;
    checkForUpdate: ReturnType<typeof vi.fn>;
    activateUpdate: ReturnType<typeof vi.fn>;
  };
  let reload: ReturnType<typeof vi.fn>;

  function start(): AppUpdateService {
    versionUpdates = new Subject();
    unrecoverable = new Subject();
    sw = {
      isEnabled: true,
      versionUpdates,
      unrecoverable,
      checkForUpdate: vi.fn().mockResolvedValue(false),
      activateUpdate: vi.fn().mockResolvedValue(true),
    };
    reload = vi.fn();
    TestBed.configureTestingModule({
      providers: [
        { provide: SwUpdate, useValue: sw },
        { provide: RELOAD_PAGE, useValue: reload },
      ],
    });
    const svc = TestBed.inject(AppUpdateService);
    svc.start();
    return svc;
  }

  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = '';
  });

  it('checks for a new version on start, on focus and every few minutes', () => {
    start();
    expect(sw.checkForUpdate).toHaveBeenCalledTimes(1);
    window.dispatchEvent(new Event('focus'));
    expect(sw.checkForUpdate).toHaveBeenCalledTimes(2);
    vi.advanceTimersByTime(UPDATE_CHECK_MS);
    expect(sw.checkForUpdate).toHaveBeenCalledTimes(3);
  });

  it('stops asking once the console is gone', () => {
    start();
    TestBed.resetTestingModule();
    window.dispatchEvent(new Event('focus'));
    document.dispatchEvent(new Event('visibilitychange'));
    vi.advanceTimersByTime(UPDATE_CHECK_MS);
    expect(sw.checkForUpdate).toHaveBeenCalledTimes(1);
  });

  it('does nothing without a service worker', () => {
    TestBed.configureTestingModule({
      providers: [{ provide: SwUpdate, useValue: { isEnabled: false } }],
    });
    expect(() => TestBed.inject(AppUpdateService).start()).not.toThrow();
  });

  it('gives notice, then activates the new version and reloads', async () => {
    start();
    versionUpdates.next({ type: 'VERSION_DETECTED' });
    expect(TestBed.inject(ToastService).toasts().length).toBe(0);
    versionUpdates.next({ type: 'VERSION_READY' });
    expect(
      TestBed.inject(ToastService)
        .toasts()
        .map((t) => t.title),
    ).toEqual(['A new version of the console is ready']);
    expect(reload).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(RELOAD_NOTICE_MS);
    expect(sw.activateUpdate).toHaveBeenCalled();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('reloads at once from the toast', async () => {
    start();
    versionUpdates.next({ type: 'VERSION_READY' });
    await TestBed.inject(ToastService).toasts()[0].action!.run!();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('waits while a form has unsaved changes', async () => {
    start();
    document.body.innerHTML = '<form class="ng-dirty"><input /></form>';
    versionUpdates.next({ type: 'VERSION_READY' });
    await vi.advanceTimersByTimeAsync(RELOAD_NOTICE_MS + RELOAD_RETRY_MS);
    expect(reload).not.toHaveBeenCalled();
    document.body.innerHTML = '';
    await vi.advanceTimersByTimeAsync(RELOAD_RETRY_MS);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('waits while a feature keeps unsaved work, whatever page is on screen', async () => {
    const unsaved = signal(true);
    start();
    TestBed.inject(UnsavedWorkService).hold(unsaved);
    versionUpdates.next({ type: 'VERSION_READY' });
    await vi.advanceTimersByTimeAsync(RELOAD_NOTICE_MS + RELOAD_RETRY_MS);
    expect(reload).not.toHaveBeenCalled();
    unsaved.set(false);
    await vi.advanceTimersByTimeAsync(RELOAD_RETRY_MS);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('waits while a dialog is open, a tab put away included', async () => {
    start();
    document.body.innerHTML = '<dialog open></dialog>';
    versionUpdates.next({ type: 'VERSION_READY' });
    await vi.advanceTimersByTimeAsync(RELOAD_NOTICE_MS);
    const hidden = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.advanceTimersByTimeAsync(0);
    hidden.mockRestore();
    expect(reload).not.toHaveBeenCalled();
    document.body.innerHTML = '';
    await vi.advanceTimersByTimeAsync(RELOAD_RETRY_MS);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('waits while someone is typing', async () => {
    start();
    document.body.innerHTML = '<textarea></textarea>';
    document.querySelector('textarea')!.focus();
    versionUpdates.next({ type: 'VERSION_READY' });
    await vi.advanceTimersByTimeAsync(RELOAD_NOTICE_MS);
    expect(reload).not.toHaveBeenCalled();
  });

  it('recovers from an unrecoverable state by reloading', async () => {
    start();
    unrecoverable.next({ type: 'UNRECOVERABLE_STATE', reason: 'hash mismatch' });
    await vi.advanceTimersByTimeAsync(RELOAD_NOTICE_MS);
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
