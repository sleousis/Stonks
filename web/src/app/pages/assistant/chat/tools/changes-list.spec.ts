import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { COPY } from '../copy';
import { ChangesList } from './changes-list';

describe('ChangesList', () => {
  it('CHAT-TOOL-15: each change stays as one line naming it, linking to what changed', () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const f = TestBed.createComponent(ChangesList);
    f.componentRef.setInput('changes', [
      {
        summary: 'Created watchlist Semis',
        toolCallId: 't1',
        link: '/watchlists/semis',
        undo: true,
      },
      { summary: 'Created alert', toolCallId: 't2', link: 'javascript:alert(1)', undo: false },
    ]);
    f.detectChanges();
    const el = f.nativeElement as HTMLElement;
    expect(el.querySelector('h4')?.textContent).toBe(COPY['C-TOOL-15']);
    const links = el.querySelectorAll('a');
    expect(links.length).toBe(1);
    expect(links[0].getAttribute('href')).toBe('/watchlists/semis');
    expect(el.textContent).toContain('Created alert');
    const undo = vi.fn();
    f.componentInstance.undo.subscribe(undo);
    const buttons = Array.from(el.querySelectorAll('button')).filter(
      (b) => b.textContent?.trim() === 'Undo',
    );
    expect(buttons.length).toBe(1);
    buttons[0].click();
    expect(undo).toHaveBeenCalledWith('t1');
  });

  it('CHAT-TOOL-9: an undone change says Undone and offers no Undo', () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const f = TestBed.createComponent(ChangesList);
    f.componentRef.setInput('changes', [
      { summary: 'Created alert', toolCallId: 't1', undo: false, undone: true },
    ]);
    f.detectChanges();
    const el = f.nativeElement as HTMLElement;
    expect(el.querySelector('.undone')?.textContent).toBe(COPY['C-TOOL-26']);
    const labels = Array.from(el.querySelectorAll('button')).map((b) => b.textContent?.trim());
    expect(labels).not.toContain('Undo');
  });
});
