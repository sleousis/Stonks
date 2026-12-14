import { ErrorHandler } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ApiError } from '../http/api-error';
import { ToastService } from '../notify/toast.service';
import { RELOAD_PAGE } from '../pwa/app-update.service';
import { ConsoleErrorHandler, ERROR_TOAST_QUIET_MS } from './console-error-handler';

describe('ConsoleErrorHandler (REQ-UX-RESIL-3)', () => {
  let handler: ErrorHandler;
  let toasts: ToastService;
  const log = vi.fn();
  const reload = vi.fn();

  beforeEach(() => {
    log.mockReset();
    reload.mockReset();
    TestBed.configureTestingModule({
      providers: [
        { provide: ErrorHandler, useExisting: ConsoleErrorHandler },
        { provide: RELOAD_PAGE, useValue: reload },
      ],
    });
    handler = TestBed.inject(ErrorHandler);
    TestBed.inject(ConsoleErrorHandler).log = log;
    toasts = TestBed.inject(ToastService);
  });

  it('logs an uncaught error and shows one plain toast with Reload', () => {
    const error = new TypeError("Cannot read properties of undefined (reading 'x')");
    handler.handleError(error);
    expect(log).toHaveBeenCalledWith('Uncaught error', error);
    const [toast, ...rest] = toasts.toasts();
    expect(rest).toEqual([]);
    expect(toast.title).toBe('Something went wrong on this page');
    expect(toast.message).not.toContain('undefined');
    expect(toast.action?.label).toBe('Reload');
    toast.action!.run!();
    expect(reload).toHaveBeenCalledOnce();
  });

  it('never piles up: one toast for many errors, and quiet after it is closed', () => {
    vi.useFakeTimers();
    try {
      for (let i = 0; i < 5; i++) handler.handleError(new Error(`e${i}`));
      expect(log).toHaveBeenCalledTimes(5);
      expect(toasts.toasts()).toHaveLength(1);
      toasts.dismiss(toasts.toasts()[0].id);
      handler.handleError(new Error('again'));
      expect(toasts.toasts()).toHaveLength(0);
      vi.advanceTimersByTime(ERROR_TOAST_QUIET_MS);
      handler.handleError(new Error('later'));
      expect(toasts.toasts()).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('only logs what the person already knows or what is no failure', () => {
    const api = new ApiError(500, 'Error', 'already said');
    handler.handleError(api);
    handler.handleError({ rejection: api });
    handler.handleError(new DOMException('stopped', 'AbortError'));
    handler.handleError(new Error('wrapped', { cause: new Error('ResizeObserver loop limit') }));
    expect(log).toHaveBeenCalledTimes(4);
    expect(toasts.toasts()).toEqual([]);
  });
});
