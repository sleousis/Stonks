import { TestBed } from '@angular/core/testing';

import { COPY } from './copy';
import { EndingLine, endingView } from './ending-line';

describe('ending line', () => {
  it('CHAT-QUEUE-4: a stopped answer reads Stopped and offers Retry', () => {
    const v = endingView('stopped', null, null, 8, false)!;
    expect(v.text).toBe(COPY['C-END-6']);
    expect(v.action).toBe('retry');
    expect(v.failure).toBe(false);
  });

  it('CHAT-QUEUE-4: Retry is a button that emits', () => {
    const f = TestBed.createComponent(EndingLine);
    f.componentRef.setInput('ending', 'stopped');
    f.detectChanges();
    const spy = vi.fn();
    f.componentInstance.act.subscribe(spy);
    const b = f.nativeElement.querySelector('[data-ending-action]') as HTMLButtonElement;
    expect(b.textContent?.trim()).toBe('Retry');
    b.click();
    expect(spy).toHaveBeenCalledWith('retry');
  });

  it('CHAT-FAIL: real failures are a callout with a plain reason; admins see the fix', () => {
    const v = endingView(null, { code: 'model_offline', message: 'x' }, null, 8, true)!;
    expect(v.failure).toBe(true);
    expect(v.fix).toBeTruthy();
    expect(
      endingView(null, { code: 'model_offline', message: 'x' }, null, 8, false)!.fix,
    ).toBeNull();
    expect(endingView('length', null, null, 8, false)!.action).toBe('continue');
    expect(endingView('max_steps', null, null, 8, false)!.action).toBe('keep_going');
    expect(endingView(null, null, null, 8, false)).toBeNull();
  });
});
