import { TestBed } from '@angular/core/testing';

import { ModeStamp } from './mode-stamp';

function render(live: boolean) {
  const f = TestBed.createComponent(ModeStamp);
  f.componentRef.setInput('live', live);
  f.detectChanges();
  return f.nativeElement as HTMLElement;
}

function styles(): string {
  return Array.from(document.querySelectorAll('style'))
    .map((s) => s.textContent ?? '')
    .join('\n')
    .replace(/\[_ng(content|host)-[^\]]*\]/g, '')
    .replace(/["']/g, '');
}

describe('ModeStamp', () => {
  it('says PAPER or LIVE in words, with a hidden note on real money', () => {
    expect(render(false).querySelector('.stamp')?.textContent).toContain('PAPER');
    const live = render(true).querySelector('.stamp')!;
    expect(live.getAttribute('data-mode')).toBe('live');
    expect(live.textContent).toContain('LIVE');
    expect(live.querySelector('.visually-hidden')?.textContent).toContain('real money');
  });

  it('CHAT-A11Y-17: in forced colours LIVE keeps a thick solid frame and PAPER a dashed one', () => {
    render(true);
    const forced = styles().split('forced-colors: active').slice(1).join('');
    expect(forced).toMatch(/data-mode=live\][^{]*\{[^}]*border:\s*2px solid CanvasText/);
    expect(forced).toMatch(/\.stamp[^{]*\{[^}]*border-style:\s*dashed/);
  });
});
