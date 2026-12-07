import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { ConfirmService } from '../../core/confirm/confirm.service';
import { LinkGuard, linkDecision } from './link-guard';

@Component({
  imports: [LinkGuard],
  template: `<div appLinkGuard>
    <a id="in" href="/portfolios/pf_1">in</a>
    <a id="out" href="https://www.sec.gov/x?y=1" target="_blank">out</a>
    <a id="plain" href="https://example.com/">plain</a>
    <a id="none">none</a>
  </div>`,
})
class Host {}

describe('LinkGuard', () => {
  let confirm: ReturnType<typeof vi.fn>;
  let open: ReturnType<typeof vi.fn>;

  function render() {
    confirm = vi.fn(async () => false);
    open = vi.fn();
    vi.stubGlobal('open', open);
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: ConfirmService, useValue: { confirm } }],
    });
    const fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  afterEach(() => vi.unstubAllGlobals());

  function click(el: Element): MouseEvent {
    const event = new MouseEvent('click', { bubbles: true, cancelable: true });
    el.dispatchEvent(event);
    return event;
  }

  it('CHAT-SAFE-15: an in-app link goes through the router and never reloads the page', async () => {
    const el = render();
    const nav = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
    const event = click(el.querySelector('#in')!);
    expect(event.defaultPrevented).toBe(true);
    await Promise.resolve();
    expect(nav).toHaveBeenCalledWith('/portfolios/pf_1');
  });

  it('CHAT-SAFE-16: an external link needs one confirm, showing the full URL when it has a query', async () => {
    const el = render();
    const event = click(el.querySelector('#out')!);
    expect(event.defaultPrevented).toBe(true);
    await Promise.resolve();
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(confirm.mock.calls[0][0].message).toContain('https://www.sec.gov/x?y=1');
    expect(open).not.toHaveBeenCalled();
  });

  it('CHAT-SAFE-16: confirm opens it in a new tab without an opener', async () => {
    const el = render();
    confirm.mockResolvedValue(true);
    click(el.querySelector('#plain')!);
    await new Promise((r) => setTimeout(r, 0));
    expect(confirm.mock.calls[0][0].message).toContain('example.com');
    expect(open).toHaveBeenCalledWith('https://example.com/', '_blank', 'noopener,noreferrer');
  });

  it('CHAT-SAFE-15: nothing happens without a person clicking', () => {
    render();
    expect(confirm).not.toHaveBeenCalled();
    expect(open).not.toHaveBeenCalled();
  });

  it('CHAT-SAFE-15: blocks links with unsafe or missing hrefs', () => {
    expect(linkDecision('javascript:alert(1)')).toEqual({ kind: 'blocked' });
    expect(linkDecision(null)).toEqual({ kind: 'blocked' });
    expect(linkDecision('/x')).toEqual({ kind: 'internal', path: '/x' });
  });
});
