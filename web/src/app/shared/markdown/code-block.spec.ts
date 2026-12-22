import { TestBed } from '@angular/core/testing';

import { ANNOUNCER } from '../../pages/assistant/contracts';
import { CodeBlock } from './code-block';

describe('CodeBlock', () => {
  let writeText: ReturnType<typeof vi.fn>;

  function render(text: string, lang: string, closed: boolean) {
    writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    const fixture = TestBed.createComponent(CodeBlock);
    fixture.componentRef.setInput('text', text);
    fixture.componentRef.setInput('language', lang);
    fixture.componentRef.setInput('closed', closed);
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('CHAT-MSG-2: has its own Copy button that copies the code', async () => {
    const { fixture, el } = render('print(1)', 'python', true);
    el.querySelector<HTMLButtonElement>('.copy')!.click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(writeText).toHaveBeenCalledWith('print(1)');
    expect(el.querySelector('.copy')!.textContent).toContain('Copied');
  });

  it('CHAT-A11Y-21: Copy is always shown, never hover-only, and comes before the code in Tab order', () => {
    const { el } = render('print(1)', 'python', true);
    const focusable = Array.from(el.querySelectorAll<HTMLElement>('button, [tabindex]')).filter(
      (n) => n.getAttribute('tabindex') !== '-1',
    );
    expect(focusable.map((n) => n.tagName)).toEqual(['BUTTON', 'PRE']);
    const css = Array.from(document.querySelectorAll('style'))
      .map((s) => s.textContent ?? '')
      .join('\n');
    expect(css).not.toMatch(
      /\.copy[^{]*\{[^}]*(opacity:\s*0[;\s]|visibility:\s*hidden|display:\s*none)/,
    );
    expect(css).not.toMatch(/:hover[^{]*\.copy/);
  });

  it('CHAT-MSG-14: Copied lasts 2 s and is announced', async () => {
    vi.useFakeTimers();
    try {
      const { fixture, el } = render('x', 'ts', true);
      const announcer = TestBed.inject(ANNOUNCER);
      const spy = vi.spyOn(announcer, 'announce');
      el.querySelector<HTMLButtonElement>('.copy')!.click();
      await vi.advanceTimersByTimeAsync(0);
      fixture.detectChanges();
      expect(spy).toHaveBeenCalledWith('Copied');
      expect(el.querySelector('.copy')!.textContent).toContain('Copied');
      await vi.advanceTimersByTimeAsync(2000);
      fixture.detectChanges();
      expect(el.querySelector('.copy')!.textContent).toContain('Copy');
      expect(el.querySelector('.copy')!.textContent).not.toContain('Copied');
    } finally {
      vi.useRealTimers();
    }
  });

  it('CHAT-MSG-4: shows the language, plain text first, Copy disabled until the fence closes', () => {
    const { el } = render('const a = 1', 'typescript', false);
    expect(el.querySelector('.lang')!.textContent).toContain('typescript');
    expect(el.querySelector<HTMLButtonElement>('.copy')!.disabled).toBe(true);
    expect(el.querySelector('code span[class^="hljs"]')).toBeNull();
    expect(el.querySelector('code')!.textContent).toContain('const a = 1');
  });

  it('CHAT-MSG-4: gains colour once closed and idle', async () => {
    const { fixture, el } = render('const a = 1', 'ts', true);
    await new Promise((r) => setTimeout(r, 600));
    fixture.detectChanges();
    expect(el.querySelector('code .hljs-keyword')?.textContent).toBe('const');
  });

  it('CHAT-A11Y-9, CHAT-PHONE-2, CHAT-A11Y-11: the body is a focusable, named, ltr group that scrolls itself', () => {
    const { el } = render('x', 'bash', true);
    const pre = el.querySelector('pre')!;
    expect(pre.getAttribute('tabindex')).toBe('0');
    expect(pre.getAttribute('role')).toBe('group');
    expect(pre.getAttribute('aria-label')).toBe('Code, bash');
    expect(pre.getAttribute('dir')).toBe('ltr');
  });
});
