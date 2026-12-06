import { SheetStack } from './sheet-stack';

describe('SheetStack', () => {
  it('CHAT-QUEUE-16: Escape closes the top sheet first and reports when none is open', () => {
    const stack = new SheetStack();
    const closed: string[] = [];
    stack.push({ close: () => closed.push('menu') });
    stack.push({ close: () => closed.push('sheet') });
    expect(stack.openCount()).toBe(2);
    expect(stack.closeTop()).toBe(true);
    expect(closed).toEqual(['sheet']);
    expect(stack.closeTop()).toBe(true);
    expect(stack.closeTop()).toBe(false);
    expect(stack.openCount()).toBe(0);
  });

  it('returns focus to the trigger after a close', () => {
    const stack = new SheetStack();
    const trigger = document.createElement('button');
    document.body.append(trigger);
    stack.push({ close: () => undefined, trigger });
    stack.closeTop();
    expect(document.activeElement).toBe(trigger);
    trigger.remove();
  });

  it('a sheet closed by its own button leaves the stack', () => {
    const stack = new SheetStack();
    const handle = stack.push({ close: () => undefined });
    handle.release();
    expect(stack.openCount()).toBe(0);
  });

  it('CHAT-PHONE-15: browser back closes the top sheet and never stops a turn', () => {
    const stack = new SheetStack();
    const close = vi.fn();
    stack.push({ close });
    expect(stack.onBack()).toBe(true);
    expect(close).toHaveBeenCalled();
    expect(stack.onBack()).toBe(false);
  });
});
