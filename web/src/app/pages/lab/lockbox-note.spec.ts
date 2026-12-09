import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ApiError } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { nextRequest, tick } from '../../../testing/http';
import { LockboxNote } from './lockbox-note';
import { LabLockboxState } from './lockbox-state.service';

const START = '2025-12-09';
const REFUSAL =
  'the window reaches into the lockbox, the last 12 months from 2025-12-09, which lab runs and ' +
  'sweeps never read: end it before 2025-12-09, or ask an admin to open the lockbox with a reason';

describe('the lockbox (REQ-LAB-DATA-12)', () => {
  const admin = signal(false);
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    vi.spyOn(TestBed.inject(SessionService), 'isAdmin').mockImplementation(() => admin());
  });

  afterEach(() => {
    admin.set(false);
    controller.verify();
  });

  async function state(start: string | null = START): Promise<LabLockboxState> {
    const s = TestBed.inject(LabLockboxState);
    expect(s.start()).not.toBeUndefined(); // the stand-in, while the server answers
    (await nextRequest(controller, '/api/lab/lockbox')).flush({ months: 12, start, openings: [] });
    await tick();
    return s;
  }

  describe('LabLockboxState', () => {
    it("reads the server's start and the last safe day", async () => {
      const s = await state();
      expect(s.start()).toBe(START);
      expect(s.safeEnd()).toBe('2025-12-08');
      expect(s.reaches('2025-12-08')).toBe(false);
      expect(s.reaches('2025-12-09')).toBe(true);
    });

    it('holds a window into it unless an admin gives a reason', async () => {
      const s = await state();
      expect(s.blocks('2026-01-01', '')).toBe(true);
      expect(s.blocks('2026-01-01', 'final check')).toBe(true);
      expect(s.reason('2026-01-01', 'final check')).toBeUndefined();
      admin.set(true);
      expect(s.blocks('2026-01-01', '  ')).toBe(true);
      expect(s.blocks('2026-01-01', 'final check')).toBe(false);
      expect(s.reason('2026-01-01', ' final check ')).toBe('final check');
      expect(s.reason('2025-01-01', 'final check')).toBeUndefined();
    });

    it('holds nothing when the lockbox is off', async () => {
      const s = await state(null);
      expect(s.reaches('2026-12-09')).toBe(false);
      expect(s.blocks('2026-12-09', '')).toBe(false);
    });

    it('keeps a refusal for its end, reads the lockbox again and does not toast it', async () => {
      const s = await state();
      const error = vi.spyOn(TestBed.inject(ToastService), 'error');
      const refusal = new ApiError(422, 'Check what you entered', REFUSAL, [], null, null, {
        detail: REFUSAL,
      });
      await expect(s.send('2025-11-30', () => Promise.reject(refusal))).rejects.toBe(refusal);
      expect(error).not.toHaveBeenCalled();
      expect(s.reaches('2025-11-30')).toBe(true);
      (await nextRequest(controller, '/api/lab/lockbox')).flush({
        months: 13,
        start: '2025-11-09',
        openings: [],
      });
      await tick();
      expect(s.safeEnd()).toBe('2025-11-08');
    });

    it('toasts any other failure', async () => {
      const s = await state();
      const error = vi.spyOn(TestBed.inject(ToastService), 'error');
      const other = new ApiError(422, 'Check what you entered', 'the window is too long');
      await expect(s.send('2025-01-01', () => Promise.reject(other))).rejects.toBe(other);
      expect(error).toHaveBeenCalledWith('the window is too long', 'Check what you entered');
    });
  });

  describe('LockboxNote', () => {
    let fixture: ComponentFixture<LockboxNote>;
    let el: HTMLElement;
    const fixed: string[] = [];
    const reasons: string[] = [];

    async function create(end: string, reason = ''): Promise<void> {
      await state();
      fixture = TestBed.createComponent(LockboxNote);
      fixture.componentRef.setInput('end', end);
      fixture.componentRef.setInput('idPrefix', 'x');
      fixture.componentRef.setInput('reason', reason);
      fixture.componentInstance.fix.subscribe((d) => fixed.push(d));
      fixture.componentInstance.reasonChange.subscribe((r) => reasons.push(r));
      fixture.detectChanges();
      el = fixture.nativeElement;
    }

    beforeEach(() => {
      fixed.length = 0;
      reasons.length = 0;
    });

    it('says nothing while the window ends before it', async () => {
      await create('2025-12-08');
      expect(el.textContent?.trim()).toBe('');
    });

    it('says it in plain words with a one-click fix, and no reason field for others', async () => {
      await create('2026-12-09');
      expect(el.textContent).toContain(
        'This window reaches into the lockbox: the last 12 months from 2025-12-09.',
      );
      const fix = el.querySelector<HTMLButtonElement>('#x-lockbox-fix')!;
      expect(fix.textContent?.trim()).toBe('End on 2025-12-08');
      fix.click();
      expect(fixed).toEqual(['2025-12-08']);
      expect(el.querySelector('#x-lockbox-reason')).toBeNull();
    });

    it('offers an admin the reason field, and drops the fix once a reason is given', async () => {
      admin.set(true);
      await create('2026-12-09');
      const input = el.querySelector<HTMLInputElement>('#x-lockbox-reason')!;
      expect(el.textContent).toContain('Open the lockbox');
      input.value = 'Final check';
      input.dispatchEvent(new Event('input'));
      expect(reasons).toEqual(['Final check']);
      fixture.componentRef.setInput('reason', 'Final check');
      fixture.detectChanges();
      expect(el.querySelector('#x-lockbox-fix')).toBeNull();
      expect(el.textContent).toContain('This run reads the lockbox');
    });
  });
});
